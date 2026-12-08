"""WOSB CORP - lightweight mobile receiver for WOSB Code reports.

The desktop AI agent WOSB Code pushes completed task reports (summary, steps,
diffs) to https://ai.wosb-chat.us.ci. This app only receives and displays them:

- connection screen: server URL + personal API key (wosb-api//...), stored locally;
- report feed: polls /api/corp/feed every 4 seconds, pull-to-refresh, cards with
  status/workdir/model/time/summary and collapsible steps with diff highlighting;
- clear feed, in-app notifications for new reports.
"""

import asyncio
import json
import os
from datetime import datetime

import flet as ft
import requests

DEFAULT_URL = "https://ai.wosb-chat.us.ci"
K_KEY = "wosb_corp_api_key"
K_URL = "wosb_corp_server_url"

BG = "#0d0f12"
PANEL = "#14171c"
FIELD = "#101318"
BORDER = "#2a2f37"
TEXT = "#e9ecef"
MUTED = "#98a1ab"
ACCENT = "#e05a36"
OK = "#8fd3a8"
ERR = "#e79a9a"
WARN = "#e7c27a"
BLUE = "#7fb4e8"
POLL_SECONDS = 4

STATUS = {
    "done": ("Готово", OK),
    "error": ("Ошибка", ERR),
    "running": ("В работе", WARN),
    "info": ("Инфо", MUTED),
}


# --------------------------------------------------------------------------
# HTTP (receiver only)
# --------------------------------------------------------------------------
def _json(resp):
    try:
        data = resp.json()
    except Exception:
        data = {"error": (resp.text or "")[:300]}
    return data if isinstance(data, dict) else {"error": str(data)}


def api_feed(url, key, since_id=0, limit=20):
    query = f"?since_id={int(since_id)}&limit={int(limit)}" if since_id else f"?limit={int(limit)}"
    r = requests.get(url.rstrip("/") + "/api/corp/feed" + query,
                     headers={"Authorization": f"Bearer {key}"}, timeout=25)
    if not r.ok:
        raise RuntimeError(_json(r).get("error") or f"HTTP {r.status_code}")
    return _json(r)


def api_clear(url, key):
    r = requests.post(url.rstrip("/") + "/api/corp/clear",
                      headers={"Authorization": f"Bearer {key}",
                               "Content-Type": "application/json"}, json={}, timeout=25)
    if not r.ok:
        raise RuntimeError(_json(r).get("error") or f"HTTP {r.status_code}")
    return _json(r)


# --------------------------------------------------------------------------
# Local storage (client_storage, SharedPreferences fallback on Flet 1.x)
# --------------------------------------------------------------------------
class Store:
    def __init__(self, page):
        self.page = page
        self.client = getattr(page, "client_storage", None)
        self.prefs = None
        self.memory = {}
        if self.client is None:
            try:
                self.prefs = ft.SharedPreferences()
                page.services.append(self.prefs)
            except Exception:
                self.prefs = None

    async def _pref(self, method, *args):
        if self.prefs is None:
            return None
        try:
            return await asyncio.wait_for(getattr(self.prefs, method)(*args), timeout=5)
        except Exception:
            return None

    async def get(self, key):
        if self.client is not None:
            try:
                return self.client.get(key)
            except Exception:
                pass
        value = await self._pref("get", key)
        return value if value is not None else self.memory.get(key)

    async def set(self, key, value):
        self.memory[key] = value
        if self.client is not None:
            try:
                self.client.set(key, value)
                return
            except Exception:
                pass
        await self._pref("set", key, value)

    async def remove(self, key):
        self.memory.pop(key, None)
        if self.client is not None:
            try:
                self.client.remove(key)
                return
            except Exception:
                pass
        await self._pref("remove", key)


# --------------------------------------------------------------------------
# UI helpers
# --------------------------------------------------------------------------
def field(**kwargs):
    kwargs.setdefault("bgcolor", FIELD)
    kwargs.setdefault("color", TEXT)
    kwargs.setdefault("text_size", 14)
    kwargs.setdefault("border", ft.OutlineInputBorder(
        side=ft.BorderSide(1, BORDER), border_radius=10))
    kwargs.setdefault("focused_border_color", ACCENT)
    return ft.TextField(**kwargs)


def pretty_time(item):
    ts = item.get("timestamp") or item.get("created_at")
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%d.%m %H:%M")
    except Exception:
        return ""


def diff_text(diff):
    spans = []
    for line in str(diff).splitlines()[:250]:
        if line.startswith("+") and not line.startswith("+++"):
            color = OK
        elif line.startswith("-") and not line.startswith("---"):
            color = ERR
        elif line.startswith("@@"):
            color = BLUE
        else:
            color = MUTED
        spans.append(ft.TextSpan(text=line + "\n", style=ft.TextStyle(
            color=color, font_family="monospace", size=10)))
    return ft.Text(spans=spans, selectable=True)


def step_view(step):
    status = str(step.get("status") or "")
    head = ft.Row([
        ft.Text("✓" if status == "ok" else "!", size=12,
                color=OK if status == "ok" else ERR, weight=ft.FontWeight.BOLD),
        ft.Text(step.get("title") or step.get("tool") or "шаг", size=12,
                weight=ft.FontWeight.BOLD, color=TEXT, expand=True),
    ], spacing=6)
    parts = [head]
    if step.get("path"):
        parts.append(ft.Text(str(step["path"]), size=10, color=MUTED))
    if step.get("result"):
        parts.append(ft.Text(str(step["result"])[:2500], size=11, color=TEXT, selectable=True))
    if step.get("diff"):
        parts.append(diff_text(step["diff"]))
    return ft.Container(
        bgcolor=FIELD, border_radius=8, padding=8,
        content=ft.Column(parts, spacing=4, tight=True),
    )


def report_card(item):
    status_key = str(item.get("status") or "info")
    status_label, status_color = STATUS.get(status_key, (status_key, MUTED))
    steps = item.get("steps") or []
    meta = []
    if item.get("workdir"):
        meta.append(ft.Text(f"📁 {item['workdir']}", size=10, color=MUTED))
    if item.get("model"):
        meta.append(ft.Text(f"🤖 {item['model']}", size=10, color=MUTED))
    if pretty_time(item):
        meta.append(ft.Text(f"🕒 {pretty_time(item)}", size=10, color=MUTED))
    body = [
        ft.Row([
            ft.Text(str(item.get("title") or "Задача WOSB Code"), size=14,
                    weight=ft.FontWeight.BOLD, color=TEXT, expand=True),
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                border=ft.Border.all(1, status_color),
                border_radius=99,
                content=ft.Text(status_label, size=10, color=status_color,
                                weight=ft.FontWeight.BOLD),
            ),
        ], spacing=8),
        ft.Row(meta, spacing=10, wrap=True),
    ]
    if item.get("summary"):
        body.append(ft.Text(str(item["summary"]), size=13, color=TEXT,
                            selectable=True, line_height=1.45))
    if steps:
        body.append(ft.ExpansionTile(
            title=ft.Text(f"Шаги ({len(steps)})", size=12, color=MUTED),
            controls=[step_view(s) for s in steps if isinstance(s, dict)],
            controls_padding=ft.Padding.only(left=4, right=4, bottom=6),
            tile_padding=ft.Padding.symmetric(horizontal=4),
        ))
    return ft.Container(
        bgcolor=PANEL,
        border=ft.Border.all(1, BORDER),
        border_radius=14,
        padding=12,
        content=ft.Column(body, spacing=8, tight=True),
    )


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------
async def main(page: ft.Page):
    page.title = "WOSB CORP"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = BG
    page.padding = 0

    store = Store(page)
    state = {"url": DEFAULT_URL, "key": "", "last_id": 0, "connected": False,
             "items": [], "busy": False}

    # ---------------------------------------------------------------- settings
    url_field = field(label="Сервер", value=DEFAULT_URL, hint_text=DEFAULT_URL)
    key_field = field(label="API-ключ (wosb-api//…)", password=True,
                      can_reveal_password=True, hint_text="wosb-api//...")
    settings_status = ft.Text("", size=12, color=MUTED)

    check_btn = ft.Button("Проверить связь", bgcolor=PANEL, color=TEXT, height=42)
    connect_btn = ft.Button("Подключиться", bgcolor=ACCENT, color="#ffffff", height=42)

    settings_view = ft.Container(
        expand=True, padding=20, visible=True,
        content=ft.Column([
            ft.Row([
                ft.Text("WOSB", size=30, weight=ft.FontWeight.BOLD, color=TEXT),
                ft.Text("CORP", size=30, weight=ft.FontWeight.BOLD, color=ACCENT),
            ]),
            ft.Text("Приёмник отчётов от WOSB Code", size=13, color=MUTED),
            ft.Container(height=10),
            ft.Container(
                bgcolor=PANEL, border=ft.Border.all(1, BORDER), border_radius=16,
                padding=16,
                content=ft.Column([
                    ft.Text("ПОДКЛЮЧЕНИЕ", size=11, weight=ft.FontWeight.BOLD, color=MUTED),
                    url_field,
                    key_field,
                    ft.Row([check_btn, connect_btn], spacing=10),
                    settings_status,
                ], spacing=12),
            ),
            ft.Text("Ключ создаётся в профиле на ai.wosb-chat.us.ci. "
                    "Отчёты отправляет десктопный агент WOSB Code.",
                    size=11, color=MUTED),
        ], spacing=8, scroll=ft.ScrollMode.AUTO),
    )

    # ---------------------------------------------------------------- feed
    feed_list = ft.ListView(expand=True, spacing=10, padding=10)
    empty_text = ft.Text("Лента пуста. Запусти задачу в WOSB Code на ПК.",
                         size=12, color=MUTED, text_align=ft.TextAlign.CENTER)
    conn_dot = ft.Container(width=8, height=8, border_radius=99, bgcolor=MUTED)
    feed_status = ft.Text("", size=11, color=MUTED)

    async def on_refresh(e=None):
        try:
            await fetch_feed(initial=True)
        finally:
            feed_refresh.update()

    feed_refresh = ft.RefreshIndicator(
        content=ft.Column([empty_text, feed_list], expand=True),
        on_refresh=on_refresh, expand=True)

    clear_btn = ft.TextButton("Очистить ленту", style=ft.ButtonStyle(color={"": MUTED}))
    settings_btn = ft.IconButton(icon=ft.Icons.SETTINGS, icon_color=MUTED, tooltip="Настройки")

    header = ft.Container(
        bgcolor=BG, padding=ft.Padding.only(left=14, right=8, top=10, bottom=6),
        content=ft.Row([
            ft.Text("WOSB", size=19, weight=ft.FontWeight.BOLD, color=TEXT),
            ft.Text("CORP", size=19, weight=ft.FontWeight.BOLD, color=ACCENT),
            conn_dot,
            ft.Container(expand=True),
            feed_status,
            settings_btn,
        ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )

    feed_view = ft.Column([
        header,
        ft.Container(expand=True, content=feed_refresh),
        ft.Container(
            bgcolor=PANEL, padding=ft.Padding.only(left=8, right=8, bottom=4),
            content=ft.Row([clear_btn, ft.Container(expand=True),
                            ft.TextButton("Обновить", on_click=on_refresh,
                                          style=ft.ButtonStyle(color={"": ACCENT}))]),
        ),
    ], expand=True, spacing=0, visible=False)

    page.add(feed_view, settings_view)

    # ---------------------------------------------------------------- logic
    def set_connected(value):
        state["connected"] = bool(value)
        conn_dot.bgcolor = OK if value else MUTED
        page.update()

    async def fetch_feed(initial=False):
        if state["busy"] or not state["key"]:
            return
        state["busy"] = True
        try:
            since = 0 if initial else state["last_id"]
            data = await asyncio.to_thread(api_feed, state["url"], state["key"], since, 20)
            items = data.get("items") or []
            if initial:
                state["items"] = []
                feed_list.controls.clear()
            new_items = []
            for item in items:
                item_id = int(item.get("id") or 0)
                if any(int(x.get("id") or 0) == item_id for x in state["items"]):
                    continue
                state["items"].append(item)
                new_items.append(item)
            # newest first
            for item in reversed(new_items):
                feed_list.controls.insert(0, report_card(item))
            state["last_id"] = max([state["last_id"]] + [int(i.get("id") or 0) for i in items])
            empty_text.visible = not state["items"]
            set_connected(True)
            feed_status.value = ""
            if new_items and not initial:
                page.show_dialog(ft.SnackBar(
                    ft.Text(f"Новый отчёт от WOSB Code: {new_items[-1].get('title') or ''}"),
                    bgcolor=PANEL, duration=4000))
            page.update()
        except Exception as exc:
            set_connected(False)
            feed_status.value = "нет связи"
            feed_status.color = ERR
            if initial:
                empty_text.visible = True
                empty_text.value = f"Ошибка: {exc}"
            page.update()
        finally:
            state["busy"] = False

    async def poll_loop():
        while True:
            await asyncio.sleep(POLL_SECONDS)
            if state["connected"] and state["key"]:
                await fetch_feed(initial=False)

    async def do_check(e=None):
        url = (url_field.value or DEFAULT_URL).strip().rstrip("/")
        key = (key_field.value or "").strip()
        if not key:
            settings_status.value = "Введите API-ключ."
            settings_status.color = ERR
            page.update()
            return
        settings_status.value = "Проверяем…"
        settings_status.color = MUTED
        page.update()
        try:
            data = await asyncio.to_thread(api_feed, url, key, 0, 1)
            count = len(data.get("items") or [])
            settings_status.value = f"Связь есть. Последних отчётов: {count}."
            settings_status.color = OK
        except Exception as exc:
            settings_status.value = f"Ошибка: {exc}"
            settings_status.color = ERR
        page.update()

    async def do_connect(e=None):
        url = (url_field.value or DEFAULT_URL).strip().rstrip("/")
        key = (key_field.value or "").strip()
        if not key:
            settings_status.value = "Введите API-ключ."
            settings_status.color = ERR
            page.update()
            return
        state.update(url=url, key=key, last_id=0)
        await store.set(K_URL, url)
        await store.set(K_KEY, key)
        settings_view.visible = False
        feed_view.visible = True
        page.update()
        await on_refresh()

    async def disconnect(e=None):
        state.update(key="", last_id=0, items=[], connected=False)
        feed_list.controls.clear()
        await store.remove(K_KEY)
        feed_view.visible = False
        settings_view.visible = True
        key_field.value = ""
        page.update()

    def open_settings(e=None):
        url_field.value = state["url"]
        key_field.value = state["key"]
        settings_view.visible = True
        feed_view.visible = False
        page.update()

    async def clear_feed(e=None):
        async def confirmed(e2=None):
            page.pop_dialog()
            try:
                await asyncio.to_thread(api_clear, state["url"], state["key"])
                state["items"] = []
                state["last_id"] = 0
                feed_list.controls.clear()
                empty_text.visible = True
                empty_text.value = "Лента пуста. Запусти задачу в WOSB Code на ПК."
                page.update()
            except Exception as exc:
                page.show_dialog(ft.SnackBar(ft.Text(f"Ошибка очистки: {exc}")))

        page.show_dialog(ft.AlertDialog(
            title=ft.Text("Очистить ленту?"),
            content=ft.Text("Все полученные отчёты будут удалены."),
            actions=[
                ft.TextButton("Отмена", on_click=lambda e2: page.pop_dialog()),
                ft.Button("Очистить", bgcolor=ACCENT, color="#ffffff", on_click=confirmed),
            ],
        ))

    check_btn.on_click = do_check
    connect_btn.on_click = do_connect
    settings_btn.on_click = open_settings
    clear_btn.on_click = clear_feed

    page.run_task(poll_loop)

    # ---------------------------------------------------------------- restore
    saved_url = await store.get(K_URL)
    saved_key = await store.get(K_KEY)
    if saved_url:
        url_field.value = saved_url
        state["url"] = str(saved_url)
    if saved_key:
        key_field.value = saved_key
        state["key"] = str(saved_key)
        settings_view.visible = False
        feed_view.visible = True
        page.update()
        await on_refresh()
    else:
        page.update()


if __name__ == "__main__":
    ft.run(main)
