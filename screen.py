"""Reads and presses the real controls of ONE window through UI Automation.

UI Automation is the Windows interface screen readers use. It gives the names
of buttons instead of pixels, and presses them without moving the mouse. Only
the page inside the chosen window is ever read or pressed.
"""
import asyncio
import ctypes
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

KINDS = {50000: "button", 50004: "field", 50005: "link", 50019: "tab", 50002: "checkbox"}
NAME, KIND, ENABLED, OFFSCREEN, AUTO_ID = 30005, 30003, 30010, 30022, 30011
DOCUMENT = 50030
INVOKE, VALUE = 10000, 10002


def letters(n):
    """0 -> A, 25 -> Z, 26 -> AA. Not numbers: the model mixed up control 3 with ticket 4823."""
    return (letters(n // 26 - 1) if n > 25 else "") + chr(65 + n % 26)


def find_window(title):
    """The visible browser window with exactly this title, or None."""
    found, user32 = [], ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        text, kind = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, text, 256)
        user32.GetClassNameW(hwnd, kind, 64)
        if text.value == title and kind.value == "Chrome_WidgetWin_1" and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True
    user32.EnumWindows(each, 0)
    return found[0] if found else None


class Screen:
    def __init__(self, title):
        self.title, self.ids, self.elements = title, {}, {}
        self.status = ""                             # what the page says just happened
        self.changed_at = None                       # when the page showed the last press
        self.worker = ThreadPoolExecutor(1)          # COM objects stay on one thread
        self.worker.submit(self._start).result()

    def _start(self):
        import comtypes
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U, self.gone = U, comtypes.COMError
        self.uia = comtypes.client.CreateObject("{e22ad333-b25f-460c-83d0-0581107395c9}", interface=U.IUIAutomation2)
        # By default Windows first tries to bring the window to the front, and when it
        # cannot, every press waits exactly 2 seconds. Off: about 40 ms.
        self.uia.AutoSetFocus = False
        self.cache = self.uia.CreateCacheRequest()
        for p in (NAME, KIND, ENABLED, OFFSCREEN, AUTO_ID):
            self.cache.AddProperty(p)

    def _read(self):
        for tries_left in (2, 1, 0):
            try:
                return self._read_once()
            except self.gone:                        # the page was being rebuilt: look again
                if not tries_left:
                    raise
                time.sleep(0.02)

    def _read_once(self):
        hwnd = find_window(self.title)
        if not hwnd:
            raise RuntimeError(f'The window "{self.title}" is not open')
        root = self.uia.ElementFromHandle(hwnd)
        # The page only: never the browser's own buttons, such as Close.
        page = root.FindFirst(4, self.uia.CreatePropertyCondition(KIND, DOCUMENT))
        if not page:
            return {}
        found = page.FindAllBuildCache(4, self.uia.ControlViewCondition, self.cache)
        frame, elements, seen = {}, {}, {}
        for i in range(found.Length):
            e = found.GetElement(i)
            try:
                kind, name = KINDS.get(e.CachedControlType), e.CachedName
                usable = e.CachedIsEnabled and not e.CachedIsOffscreen
                if e.CachedAutomationId == "status":
                    inner = e.FindFirst(4, self.uia.CreateTrueCondition())
                    self.status = (inner.CurrentName if inner else "") or name or ""
            except self.gone:
                continue                             # it left the page while we were reading
            if not kind or not name or not usable:
                continue
            label = f'{kind} "{name}"'
            seen[label] = seen.get(label, 0) + 1
            if seen[label] > 1:
                label += f" ({seen[label]})"
            # A control keeps its number for good, so one appearing above it
            # cannot turn "press C" into a press on something else.
            n = self.ids.setdefault(label, letters(len(self.ids)))
            frame[n], elements[n] = label, e
        self.elements = elements
        return frame

    def _press(self, target, label, text):
        # Read again right here: the last look may be 150 ms old.
        if self._read().get(target) != label:
            return False
        try:
            self._do(self.elements[target], label, text)
        except self.gone as e:
            # Windows can report an error for a press that did land, because the
            # button was redrawn by it. The page's reaction decides, not this.
            self.last_error = e
        return True

    def _do(self, e, label, text):
        U = self.U
        if text:
            p = e.GetCurrentPattern(VALUE)
            p.QueryInterface(U.IUIAutomationValuePattern).SetValue(text)
        elif label.startswith("field"):
            e.SetFocus()
        else:
            p = e.GetCurrentPattern(INVOKE)
            p.QueryInterface(U.IUIAutomationInvokePattern).Invoke()

    async def _on_worker(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.worker, fn, *args)

    async def read(self):
        return await self._on_worker(self._read)

    async def stream(self):
        while True:
            yield await self.read()
            await asyncio.sleep(0.15)

    async def press(self, target, label, text=""):
        """Press it, then check that the page reacted. Returns what the page
        says happened, or None if nothing changed within two seconds."""
        before, self.changed_at = self.status, None
        if not await self._on_worker(self._press, target, label, text):
            return None
        end = time.perf_counter() + 2
        while time.perf_counter() < end:
            await self.read()
            if self.status != before:
                self.changed_at = time.perf_counter()
                return self.status
            await asyncio.sleep(0.02)
        return None
