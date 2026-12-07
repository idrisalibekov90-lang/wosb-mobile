"""WOSB Mobile - Flet client that mirrors the WOSB Code desktop agent.

Phone-first layout:
- NavigationDrawer (page.drawer) for "+ Новый чат", working folder, СЕССИИ,
  Настройки API, bridge status;
- compact AppBar: menu, session title (ellipsis), model, settings (Шаг X/40,
  С подтверждением);
- full-width message bubbles and code cards with horizontal scrolling;
- bottom input inside SafeArea: @ file, Undo, Send.

Auth: API key wosb-api//... checked with GET /api/v1/me, kept in
page.client_storage. Sessions sync through /api/chats and
/api/v1/chat/completions (chat_id).
"""

import asyncio
import json
import os
import re
import threading
import uuid

import flet as ft
import requests

SITE_URL = os.environ.get("WOSB_SITE_URL", "https://ai.wosb-chat.us.ci").rstrip("/")

K_API_KEY = "wosb_api_key"
K_USER = "wosb_username"
K_MODEL = "wosb_model"

BG = "#0d0f12"
SIDEBAR = "#0b0d10"
CARD = "#14171c"
FIELD = "#101318"
BORDER = "#2a2f37"
TEXT = "#e9ecef"
MUTED = "#98a1ab"
ACCENT = "#e05a36"
DANGER = "#e79a9a"
OK = "#8fd3a8"
CODE_BG = "#0a0c0e"
USER_BUBBLE = "#231a15"
MAX_STEPS = 40
TIER_NAMES = {0: "Бесплатный", 1: "Премиум", 2: "Про", 3: "Ультра", 4: "Омега"}
IMAGE_MODELS = ("cf_flux_image", "cf_flux_hd", "cf_sdxl", "cf_leonardo")
IMAGE_RE = re.compile(r"!\[[^\]]*\]\((data:image/[^)\s]+)\)")


# --------------------------------------------------------------------------
# HTTP API
# --------------------------------------------------------------------------
def _json(resp):
    try:
        data = resp.json()
    except Exception:
        data = {"ok": False, "error": (resp.text or "")[:400]}
    return data if isinstance(data, dict) else {"ok": False, "error": str(data)}


def _headers(api_key):
    return {"Authorization": f"Bearer {api_key}"}


def api_me(api_key):
    r = requests.get(f"{SITE_URL}/api/v1/me", headers=_headers(api_key), timeout=30)
    return r.status_code, _json(r)


def api_models(api_key):
    r = requests.get(f"{SITE_URL}/api/v1/models", headers=_headers(api_key), timeout=30)
    return r.status_code, _json(r)


def api_chats(api_key):
    r = requests.get(f"{SITE_URL}/api/chats", headers=_headers(api_key), timeout=30)
    return r.status_code, _json(r)


def api_chat_messages(api_key, chat_id):
    r = requests.get(f"{SITE_URL}/api/chats/{chat_id}/messages", headers=_headers(api_key), timeout=30)
    return r.status_code, _json(r)


def api_new_chat(api_key):
    r = requests.post(f"{SITE_URL}/api/new_chat", headers=_headers(api_key), timeout=30)
    return r.status_code, _json(r)


def api_send_message(api_key, model, message, chat_id):
    """Used for image generation (/api/send_message handles image models)."""
    r = requests.post(
        f"{SITE_URL}/api/send_message",
        headers=_headers(api_key),
        json={"message": message, "model": model, "chat_id": chat_id},
        timeout=180,
    )
    return r.status_code, _json(r)


def api_bridge_status(api_key):
    r = requests.get(f"{SITE_URL}/api/bridge/status", headers=_headers(api_key), timeout=20)
    return r.status_code, _json(r)


def api_send_file(api_key, name, raw):
    r = requests.post(
        f"{SITE_URL}/api/bridge/send",
        headers=_headers(api_key),
        files={"file": (name, raw)},
        data={"message": "", "auto_mode": "true"},
        timeout=180,
    )
    return r.status_code, _json(r)


def stream_chat(api_key, model, chat_id, messages, on_delta, on_done, on_error):
    """Blocking SSE reader for /api/v1/chat/completions."""
    payload = {"model": model, "messages": messages, "stream": True, "chat_id": chat_id}
    try:
        with requests.post(
            f"{SITE_URL}/api/v1/chat/completions",
            json=payload,
            headers=_headers(api_key),
            stream=True,
            timeout=180,
        ) as resp:
            if resp.status_code != 200:
                on_error(f"HTTP {resp.status_code}: {(resp.text or '')[:300]}")
                return
            for raw in resp.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                line = raw.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except Exception:
                    continue
                choices = chunk.get("choices") or [{}]
                delta = (choices[0].get("delta") or {}).get("content")
                if delta:
                    on_delta(delta)
        on_done()
    except Exception as exc:
        on_error(str(exc))


# --------------------------------------------------------------------------
# Storage: page.client_storage, SharedPreferences fallback on Flet 1.x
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
# Helpers
# --------------------------------------------------------------------------
CODE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n(.*?)```", re.DOTALL)


def split_code_blocks(text):
    text = text or ""
    parts = []
    last = 0
    for m in CODE_RE.finditer(text):
        if m.start() > last:
            parts.append(("text", "", text[last:m.start()]))
        parts.append(("code", m.group(1), m.group(2)))
        last = m.end()
    if last < len(text):
        parts.append(("text", "", text[last:]))
    return parts


def file_bytes(file):
    data = getattr(file, "bytes", None)
    if data:
        try:
            return bytes(data)
        except Exception:
            return None
    path = getattr(file, "path", None)
    if path and os.path.exists(path):
        with open(path, "rb") as fh:
            return fh.read()
    return None


def input_border(color):
    return ft.OutlineInputBorder(side=ft.BorderSide(1, color), border_radius=10)


def make_field(**kwargs):
    kwargs.setdefault("bgcolor", FIELD)
    kwargs.setdefault("color", TEXT)
    kwargs.setdefault("text_size", 15)
    kwargs.setdefault("border", {
        ft.ControlState.DEFAULT: input_border(BORDER),
        ft.ControlState.FOCUSED: input_border(ACCENT),
    })
    return ft.TextField(**kwargs)


def label(text, size=11, color=MUTED):
    return ft.Text(text, size=size, color=color,
                   weight=ft.FontWeight.BOLD if size <= 12 else None)


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------
async def main(page: ft.Page):
    page.title = "WOSB Code"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = BG
    page.padding = 0

    store = Store(page)
    file_picker = ft.FilePicker()
    clipboard = ft.Clipboard()
    page.services.extend([file_picker, clipboard])

    state = {
        "api_key": "", "username": "", "model": "groq_gpt_120", "models": [],
        "chat_id": None, "chat_title": "Новый чат", "conversation": [],
        "steps": 0, "busy": False, "file": None, "undo": None,
        "workspace": "", "tier": 0, "req_today": 0, "img_today": 0,
        "image_mode": False,
    }

    # ======================================================== AUTH / API SETTINGS
    key_field = make_field(
        label="API-ключ", hint_text="wosb-api//...",
        password=True, can_reveal_password=True, autofocus=True,
    )
    auth_error = ft.Text("", color=DANGER, size=13)
    auth_status = ft.Text("Ключ берётся в профиле на ai.wosb-chat.us.ci", color=MUTED, size=12)
    paste_btn = ft.Button("Вставить из буфера", bgcolor=CARD, color=TEXT, height=44)
    connect_btn = ft.Button("Подключиться", bgcolor=ACCENT, color="#ffffff", height=44)

    auth_view = ft.Container(
        expand=True,
        padding=20,
        alignment=ft.Alignment.CENTER,
        content=ft.Column(
            [
                ft.Text("WOSB", size=36, weight=ft.FontWeight.BOLD, color=TEXT),
                ft.Text("Code · мобильный агент", size=14, color=MUTED),
                ft.Container(height=12),
                ft.Container(
                    bgcolor=CARD,
                    border=ft.Border.all(1, BORDER),
                    border_radius=16,
                    padding=18,
                    content=ft.Column(
                        [
                            label("АВТОРИЗАЦИЯ ПО API-КЛЮЧУ"),
                            key_field,
                            ft.Row([paste_btn, connect_btn], spacing=10),
                            auth_error,
                            auth_status,
                        ],
                        spacing=12,
                    ),
                ),
            ],
            spacing=6,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            scroll=ft.ScrollMode.AUTO,
        ),
    )

    # ======================================================== MAIN SHELL
    session_title = ft.Text("Новый чат", size=15, weight=ft.FontWeight.BOLD,
                            color=TEXT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True)
    step_text = ft.Text(f"Шаг 0/{MAX_STEPS}", size=12, color=MUTED)
    step_bar = ft.ProgressBar(value=0, color=ACCENT, bgcolor=BORDER, expand=True)
    model_dd = ft.Dropdown(
        options=[ft.DropdownOption(key="groq_gpt_120", text="groq_gpt_120")],
        value="groq_gpt_120",
        dense=True,
        text_size=11,
        bgcolor=FIELD,
        color=TEXT,
        width=132,
        content_padding=ft.Padding.symmetric(horizontal=6, vertical=2),
        border=ft.NoInputBorder(),
    )
    confirm_switch = ft.Switch(label="С подтверждением", value=False,
                               label_position=ft.LabelPosition.RIGHT,
                               label_text_style=ft.TextStyle(color=TEXT, size=13))
    image_switch = ft.Switch(label="Режим картинки", value=False,
                             label_position=ft.LabelPosition.RIGHT,
                             label_text_style=ft.TextStyle(color=TEXT, size=13))
    bridge_text = ft.Text("ПК: проверка…", size=11, color=MUTED)
    workspace_text = ft.Text(os.path.basename(os.getcwd()) or "wosb", size=11,
                             color=MUTED, max_lines=1,
                             overflow=ft.TextOverflow.ELLIPSIS, expand=True)
    profile_tier = ft.Text("", size=11, color=MUTED)
    profile_limits = ft.Text("", size=11, color=MUTED)

    chat_list = ft.ListView(expand=True, spacing=8, padding=4, auto_scroll=True)

    input_field = make_field(
        hint_text="Задача для WOSB Code… (@ файл)",
        multiline=True, min_lines=1, max_lines=4, expand=True,
        shift_enter=True,
    )
    send_btn = ft.IconButton(icon=ft.Icons.SEND, icon_color=ACCENT, tooltip="Отправить")
    at_btn = ft.IconButton(icon=ft.Icons.ATTACH_FILE, icon_color=MUTED, tooltip="@ прикрепить файл")
    undo_btn = ft.IconButton(icon=ft.Icons.UNDO, icon_color=MUTED, tooltip="Undo")
    file_status = ft.Text("", color=MUTED, size=11, expand=True)
    chat_file_btn = ft.Button("В чат", height=30, bgcolor=CARD, color=TEXT, disabled=True)
    server_file_btn = ft.Button("На ПК", height=30, bgcolor=CARD, color=TEXT, disabled=True)
    file_row = ft.Row([file_status, chat_file_btn, server_file_btn], spacing=6, visible=False)

    def settings_dialog():
        return ft.AlertDialog(
            title=ft.Text("Параметры"),
            content=ft.Column(
                [
                    ft.Row([step_text, step_bar], spacing=10),
                    confirm_switch,
                    image_switch,
                    ft.Container(height=4),
                    ft.Row([
                        ft.Icon(ft.Icons.DESKTOP_WINDOWS, size=14, color=MUTED),
                        bridge_text,
                    ]),
                ],
                tight=True,
                spacing=14,
            ),
            actions=[ft.TextButton("Закрыть", on_click=lambda e: page.pop_dialog())],
        )

    app_bar = ft.Container(
        bgcolor=BG,
        padding=ft.Padding.only(left=4, right=8, top=4, bottom=4),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.MENU, icon_color=TEXT, tooltip="Меню",
                              on_click=lambda e: (page.show_drawer(), page.run_task(sync_sessions))),
                session_title,
                model_dd,
                ft.IconButton(icon=ft.Icons.SETTINGS, icon_color=MUTED, tooltip="Параметры",
                              on_click=lambda e: page.show_dialog(settings_dialog())),
            ],
            spacing=0,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    input_bar = ft.SafeArea(
        bottom=True,
        content=ft.Container(
            bgcolor=SIDEBAR,
            padding=ft.Padding.only(left=4, right=4, top=4, bottom=2),
            content=ft.Column(
                [
                    file_row,
                    ft.Row(
                        [
                            at_btn,
                            input_field,
                            undo_btn,
                            send_btn,
                        ],
                        spacing=0,
                        vertical_alignment=ft.CrossAxisAlignment.END,
                    ),
                ],
                spacing=2,
                tight=True,
            ),
        ),
    )

    main_column = ft.Column([app_bar, chat_list, input_bar], expand=True, spacing=0)

    # ======================================================== DRAWER
    sessions_list = ft.ListView(expand=True, spacing=4, padding=0)
    drawer_user = ft.Text("", size=11, color=MUTED, expand=True)
    drawer = ft.NavigationDrawer(
        bgcolor=SIDEBAR,
        width=300,
        controls=[
            ft.Container(
                expand=True,
                padding=ft.Padding.only(left=14, right=14, top=14, bottom=10),
                content=ft.Column(
                    [
                        ft.Text("WOSB Code", size=18, weight=ft.FontWeight.BOLD, color=TEXT),
                        ft.Button("+  Новый чат", bgcolor=CARD, color=TEXT, height=40,
                                  on_click=lambda e: page.run_task(new_chat)),
                        ft.Container(
                            bgcolor=CARD, border_radius=8,
                            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                            on_click=lambda e: page.show_dialog(workspace_dialog()),
                            content=ft.Row([
                                ft.Icon(ft.Icons.FOLDER, size=14, color=MUTED),
                                workspace_text,
                                ft.Icon(ft.Icons.EDIT, size=12, color=MUTED),
                            ]),
                        ),
                        bridge_text,
                        ft.Container(height=6),
                        label("СЕССИИ"),
                        sessions_list,
                        ft.Divider(color=BORDER),
                        ft.Button("⚙  Настройки API", bgcolor="transparent", color=TEXT,
                                  height=36, on_click=lambda e: page.run_task(open_settings)),
                        ft.Row([
                            ft.Icon(ft.Icons.PERSON, size=14, color=MUTED),
                            drawer_user,
                            ft.IconButton(icon=ft.Icons.LOGOUT, icon_color=MUTED,
                                          tooltip="Выйти", on_click=lambda e: page.run_task(do_logout)),
                        ]),
                        profile_tier,
                        profile_limits,
                    ],
                    spacing=6,
                    expand=True,
                ),
            ),
        ],
    )
    page.drawer = drawer

    app_view = ft.Container(content=main_column, expand=True, visible=False)
    page.add(auth_view, app_view)

    # ======================================================== AUTH LOGIC
    def auth_fail(message):
        auth_error.value = message or ""
        auth_status.value = ""
        page.update()

    async def do_connect(e=None):
        key = (key_field.value or "").strip()
        if not key:
            auth_fail("Введите API-ключ.")
            return None
        if not key.startswith("wosb-"):
            auth_fail("Ключ должен начинаться с wosb-api// (или wosb-token//).")
            return None
        connect_btn.disabled = paste_btn.disabled = True
        auth_status.value = "Проверяем ключ на сервере…"
        auth_error.value = ""
        page.update()
        code, data = await asyncio.to_thread(api_me, key)
        connect_btn.disabled = paste_btn.disabled = False
        if code == 200 and data.get("ok"):
            state["api_key"] = key
            state["username"] = data.get("username") or ""
            await store.set(K_API_KEY, key)
            await store.set(K_USER, state["username"])
            auth_error.value = ""
            auth_status.value = ""
            auth_view.visible = False
            app_view.visible = True
            drawer_user.value = "@" + (state["username"] or "user")
            page.update()
            await load_models()
            await sync_sessions()
            await refresh_bridge_status()
            await load_me()
            return True
        auth_fail(data.get("error") or f"Ключ не принят (HTTP {code}).")
        return None

    async def paste_from_clipboard(e=None):
        try:
            text = await clipboard.get()
        except Exception:
            text = None
        if text:
            key_field.value = text.strip()
            page.update()

    connect_btn.on_click = do_connect
    paste_btn.on_click = paste_from_clipboard

    async def open_settings(e=None):
        page.close_drawer()
        key_field.value = state["api_key"]
        auth_view.visible = True
        app_view.visible = False
        page.update()

    async def do_logout(e=None):
        state["api_key"] = ""
        state["username"] = ""
        for k in (K_API_KEY, K_USER):
            await store.remove(k)
        key_field.value = ""
        chat_list.controls.clear()
        sessions_list.controls.clear()
        page.close_drawer()
        app_view.visible = False
        auth_view.visible = True
        page.update()

    # ======================================================== MODELS / SESSIONS
    async def load_models():
        code, data = await asyncio.to_thread(api_models, state["api_key"])
        if code in (401, 403):
            await do_logout()
            return
        items = data.get("data") if isinstance(data, dict) else None
        ids = [m.get("id") for m in (items or []) if isinstance(m, dict) and m.get("id")]
        if ids:
            state["models"] = ids
            model_dd.options = [ft.DropdownOption(key=m, text=m) for m in ids]
            saved = await store.get(K_MODEL)
            state["model"] = saved if saved in ids else (state["model"] if state["model"] in ids else ids[0])
            model_dd.value = state["model"]
            page.update()

    async def on_model_change(e=None):
        if model_dd.value:
            state["model"] = model_dd.value
            await store.set(K_MODEL, state["model"])

    model_dd.on_select = on_model_change

    def session_row(chat):
        chat_id = str(chat.get("id") or "")
        title = str(chat.get("title") or "Без названия")
        active = chat_id == state["chat_id"]

        async def open_it(e=None):
            await open_chat(chat_id, title)

        return ft.Container(
            bgcolor=ft.Colors.with_opacity(0.12, ACCENT) if active else CARD,
            border=ft.Border.all(1, ACCENT if active else "transparent"),
            border_radius=8,
            padding=ft.Padding.symmetric(horizontal=8, vertical=8),
            on_click=open_it,
            content=ft.Row([
                ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, size=13, color=MUTED),
                ft.Text(title, size=12, color=TEXT, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, expand=True),
            ], spacing=6),
        )

    async def sync_sessions():
        if not state["api_key"]:
            return
        code, data = await asyncio.to_thread(api_chats, state["api_key"])
        if code in (401, 403):
            await do_logout()
            return
        chats = data.get("chats") if isinstance(data, dict) else None
        sessions_list.controls = [session_row(c) for c in (chats or []) if isinstance(c, dict)]
        if not sessions_list.controls:
            sessions_list.controls = [ft.Text("Сессий пока нет.", size=11, color=MUTED)]
        page.update()

    async def open_chat(chat_id, title):
        state["chat_id"] = chat_id
        state["chat_title"] = title
        session_title.value = title
        chat_list.controls.clear()
        state["conversation"] = []
        code, data = await asyncio.to_thread(api_chat_messages, state["api_key"], chat_id)
        if code == 200:
            for m in data.get("messages") or []:
                role = m.get("role") or "assistant"
                content = m.get("content") or ""
                add_bubble(role, content)
                if role in ("user", "assistant"):
                    state["conversation"].append({"role": role, "content": content})
        else:
            chat_list.controls.append(ft.Text(data.get("error") or "Ошибка загрузки сессии",
                                              size=12, color=DANGER))
        page.close_drawer()
        page.update()

    async def new_chat(e=None):
        state["chat_id"] = None
        state["chat_title"] = "Новый чат"
        state["conversation"] = []
        state["steps"] = 0
        state["undo"] = None
        session_title.value = "Новый чат"
        step_text.value = f"Шаг 0/{MAX_STEPS}"
        step_bar.value = 0
        chat_list.controls.clear()
        chat_list.controls.append(ft.Text("Новая сессия WOSB Code. Введите задачу.",
                                          size=12, color=MUTED))
        page.close_drawer()
        page.update()
        # Create the session on the server right away (like the desktop app).
        if state["api_key"]:
            code, data = await asyncio.to_thread(api_new_chat, state["api_key"])
            if code in (200, 201) and data.get("chat_id"):
                state["chat_id"] = str(data["chat_id"])
                await sync_sessions()

    async def refresh_bridge_status():
        code, data = await asyncio.to_thread(api_bridge_status, state["api_key"])
        if code == 200 and data.get("ok"):
            if data.get("pc_online"):
                bridge_text.value = f"ПК: онлайн · {data.get('hostname') or 'ПК'}"
                bridge_text.color = OK
            else:
                bridge_text.value = "ПК: офлайн (файлы останутся на сервере)"
                bridge_text.color = MUTED
        else:
            bridge_text.value = "ПК: статус недоступен"
            bridge_text.color = MUTED
        page.update()

    async def load_me():
        code, data = await asyncio.to_thread(api_me, state["api_key"])
        if code == 200 and data.get("ok"):
            state["tier"] = int(data.get("tier") or 0)
            state["req_today"] = int(data.get("daily_requests") or 0)
            state["img_today"] = int(data.get("daily_images") or 0)
            profile_tier.value = f"Тариф: {TIER_NAMES.get(state['tier'], state['tier'])}"
            profile_limits.value = (f"Сегодня: {state['req_today']} запросов · "
                                    f"{state['img_today']} картинок")
            page.update()

    def workspace_dialog():
        field = make_field(label="Рабочая директория", value=state["workspace"],
                           hint_text=r"например: C:\Projects\app или /home/user/app")

        def apply(e=None):
            state["workspace"] = (field.value or "").strip()
            name = os.path.basename(state["workspace"].rstrip("\\/"))
            workspace_text.value = name or state["workspace"] or (os.path.basename(os.getcwd()) or "wosb")
            page.run_task(store.set, "wosb_workspace", state["workspace"])
            page.pop_dialog()
            page.update()

        return ft.AlertDialog(
            title=ft.Text("Рабочая директория / проект"),
            content=ft.Column([
                ft.Text("Передаётся агенту в контексте каждого запроса.", size=12, color=MUTED),
                field,
            ], tight=True, spacing=10),
            actions=[
                ft.TextButton("Отмена", on_click=lambda e: page.pop_dialog()),
                ft.Button("Применить", bgcolor=ACCENT, color="#ffffff", on_click=apply),
            ],
        )

    # ======================================================== BUBBLES
    def make_code_card(lang, code):
        return ft.Container(
            expand=True,
            bgcolor=CODE_BG,
            border=ft.Border.all(1, BORDER),
            border_radius=10,
            padding=ft.Padding.only(left=10, right=6, top=2, bottom=8),
            content=ft.Column(
                [
                    ft.Row([
                        ft.Text((lang or "code").upper(), size=10, color=MUTED, expand=True),
                        ft.Button("Копировать", height=26, bgcolor="#1b1f25", color=TEXT,
                                  action=ft.CopyToClipboard(code)),
                    ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Row(
                        [ft.Text(code, selectable=True, font_family="monospace",
                                 size=12, color="#d9dee5", no_wrap=True)],
                        scroll=ft.ScrollMode.AUTO,
                    ),
                ],
                spacing=0, tight=True,
            ),
        )

    def add_text_with_images(column, body):
        last = 0
        for m in IMAGE_RE.finditer(body):
            before = body[last:m.start()].strip()
            if before:
                column.controls.append(ft.Text(before, selectable=True, size=14, color=TEXT))
            column.controls.append(
                ft.Image(src=m.group(1), fit=ft.BoxFit.CONTAIN, expand=True, border_radius=8))
            last = m.end()
        rest = body[last:].strip()
        if rest:
            column.controls.append(ft.Text(rest, selectable=True, size=14, color=TEXT))

    def fill_bubble(column, text):
        column.controls.clear()
        for kind, lang, body in split_code_blocks(text):
            if kind == "code":
                column.controls.append(make_code_card(lang, body))
            elif body.strip():
                add_text_with_images(column, body)

    def add_bubble(role, text=""):
        column = ft.Column(spacing=6, tight=True)
        if text:
            fill_bubble(column, text)
        if role == "user":
            bubble_color, alignment, radius = USER_BUBBLE, ft.MainAxisAlignment.END, \
                ft.BorderRadius.only(top_left=12, top_right=12, bottom_left=12, bottom_right=4)
        else:
            bubble_color, alignment, radius = CARD, ft.MainAxisAlignment.START, \
                ft.BorderRadius.only(top_left=12, top_right=12, bottom_left=4, bottom_right=12)
        bubble = ft.Container(
            content=column,
            bgcolor=bubble_color,
            border=ft.Border.all(1, BORDER),
            border_radius=radius,
            padding=10,
            expand=True,
        )
        row = ft.Row([bubble], alignment=alignment)
        chat_list.controls.append(row)
        chat_list.auto_scroll = True
        return column, row

    # ======================================================== SEND / UNDO
    def bump_step():
        state["steps"] = min(state["steps"] + 1, MAX_STEPS)
        step_text.value = f"Шаг {state['steps']}/{MAX_STEPS}"
        step_bar.value = state["steps"] / MAX_STEPS

    async def send_task(e=None):
        text = (input_field.value or "").strip()
        if not text or state["busy"]:
            return
        state["image_mode"] = bool(image_switch.value)
        if confirm_switch.value:
            async def confirmed(e2=None):
                page.pop_dialog()
                await _send(text)

            async def cancelled(e2=None):
                page.pop_dialog()

            page.show_dialog(ft.AlertDialog(
                title=ft.Text("С подтверждением"),
                content=ft.Text(f"Отправить задачу?\n\n{text[:300]}"),
                actions=[
                    ft.TextButton("Отмена", on_click=cancelled),
                    ft.Button("Отправить", bgcolor=ACCENT, color="#ffffff", on_click=confirmed),
                ],
            ))
            return
        await _send(text)

    def add_step_log(text):
        row = ft.Row([ft.Text(f"▸ {text}", size=11, color=MUTED)])
        chat_list.controls.append(row)
        chat_list.auto_scroll = True
        return row

    async def _send(text):
        state["busy"] = True
        send_btn.disabled = True
        input_field.value = ""
        if not state["chat_id"]:
            state["chat_id"] = "mobile-" + uuid.uuid4().hex[:8]
            session_title.value = text[:40]
        user_col, user_row = add_bubble("user", text)
        reply_col, reply_row = add_bubble("assistant")
        ring = ft.ProgressRing(width=14, height=14, stroke_width=2, color=MUTED)
        reply_col.controls.append(ring)
        state["undo"] = {"text": text, "rows": [user_row, reply_row]}
        state["conversation"].append({"role": "user", "content": text})
        bump_step()
        add_step_log(f"Шаг {state['steps']}/{MAX_STEPS} · {state['model']}"
                      + (" · генерация картинки" if state["image_mode"] else ""))
        page.update()

        if state["image_mode"]:
            img_model = "cf_flux_hd" if state["tier"] >= 4 else "cf_flux_image"
            code, data = await asyncio.to_thread(
                api_send_message, state["api_key"], img_model, text, state["chat_id"])
            ring.visible = False
            if code == 200 and data.get("reply"):
                reply = str(data["reply"])
                if data.get("chat_id"):
                    state["chat_id"] = str(data["chat_id"])
                fill_bubble(reply_col, reply)
                state["conversation"].append({"role": "assistant", "content": reply})
            else:
                fill_bubble(reply_col, f"[Ошибка генерации картинки: {data.get('error') or code}]")
            state["busy"] = False
            send_btn.disabled = False
            page.update()
            await sync_sessions()
            await load_me()
            return

        history = state["conversation"][-16:]
        if state["workspace"]:
            history = ([{"role": "system",
                         "content": f"Рабочая директория проекта: {state['workspace']}"}] + history)
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def on_delta(delta):
            loop.call_soon_threadsafe(queue.put_nowait, ("delta", delta))

        def on_done():
            loop.call_soon_threadsafe(queue.put_nowait, ("done", None))

        def on_error(err):
            loop.call_soon_threadsafe(queue.put_nowait, ("error", err))

        threading.Thread(
            target=stream_chat,
            args=(state["api_key"], state["model"], state["chat_id"], history,
                  on_delta, on_done, on_error),
            daemon=True,
        ).start()

        reply = ""
        while True:
            kind, value = await queue.get()
            if kind == "delta":
                reply += value
                reply_col.controls.clear()
                reply_col.controls.append(ft.Text(reply, selectable=True, size=14, color=TEXT))
                page.update()
            elif kind == "error":
                reply += f"\n\n[Ошибка: {value}]"
                fill_bubble(reply_col, reply)
                page.update()
                break
            else:
                break
        ring.visible = False
        if reply:
            state["conversation"].append({"role": "assistant", "content": reply})
            fill_bubble(reply_col, reply)
        state["busy"] = False
        send_btn.disabled = False
        page.update()
        await sync_sessions()
        await refresh_bridge_status()

    async def do_undo(e=None):
        undo = state.get("undo")
        if not undo:
            page.show_dialog(ft.SnackBar(ft.Text("Нечего отменять.")))
            return
        if undo.get("kind") == "attach":
            state["file"] = None
            file_status.value = ""
            file_row.visible = False
            chat_file_btn.disabled = server_file_btn.disabled = True
        else:
            for row in undo.get("rows", []):
                if row in chat_list.controls:
                    chat_list.controls.remove(row)
            input_field.value = undo.get("text", "")
            if len(state["conversation"]) >= 2:
                del state["conversation"][-2:]
        state["undo"] = None
        page.update()

    send_btn.on_click = send_task
    undo_btn.on_click = do_undo

    # ======================================================== FILES
    async def on_pick(e=None):
        try:
            files = await file_picker.pick_files(allow_multiple=False, with_data=True)
        except Exception as exc:
            file_status.value = f"Ошибка выбора файла: {exc}"
            file_row.visible = True
            page.update()
            return
        state["file"] = files[0] if files else None
        if state["file"]:
            file_status.value = f"📎 {state['file'].name}"
            file_row.visible = True
            chat_file_btn.disabled = server_file_btn.disabled = False
            state["undo"] = {"kind": "attach"}
        else:
            file_status.value = ""
            file_row.visible = False
        page.update()

    at_btn.on_click = on_pick

    async def attach_to_chat(e=None):
        file = state["file"]
        if not file:
            return
        raw = await asyncio.to_thread(file_bytes, file)
        if raw is None:
            file_status.value = "Не удалось прочитать файл."
            page.update()
            return
        content = raw.decode("utf-8", errors="replace")
        input_field.value = ((input_field.value or "").rstrip() +
                             f"\n\n[Файл: {file.name}]\n```\n{content[:20000]}\n```\n")
        file_status.value = f"📎 {file.name} прикреплён"
        page.update()

    chat_file_btn.on_click = attach_to_chat

    async def upload_file(e=None):
        file = state["file"]
        if not file:
            return
        raw = await asyncio.to_thread(file_bytes, file)
        if raw is None:
            file_status.value = "Не удалось прочитать файл."
            page.update()
            return
        server_file_btn.disabled = True
        file_status.value = "Отправляем на сервер…"
        page.update()
        code, data = await asyncio.to_thread(api_send_file, state["api_key"], file.name, raw)
        server_file_btn.disabled = False
        if code == 200 and data.get("ok"):
            file_status.value = f"Отправлено: {file.name}"
            add_bubble("assistant", f"📎 Файл `{file.name}` передан на сервер/ПК.")
        else:
            file_status.value = f"Ошибка: {data.get('error') or code}"
        await refresh_bridge_status()
        page.update()

    server_file_btn.on_click = upload_file

    # ======================================================== RESTORE
    saved_key = await store.get(K_API_KEY)
    saved_user = await store.get(K_USER)
    saved_model = await store.get(K_MODEL)
    saved_workspace = await store.get("wosb_workspace")
    if saved_workspace:
        state["workspace"] = saved_workspace
        workspace_text.value = (os.path.basename(str(saved_workspace).rstrip("\\/"))
                                or str(saved_workspace))
    if saved_model:
        state["model"] = saved_model
        model_dd.value = saved_model
    if saved_key:
        state["api_key"] = saved_key
        state["username"] = saved_user or ""
        drawer_user.value = "@" + (state["username"] or "user")
        auth_view.visible = False
        app_view.visible = True
        await load_models()
        await sync_sessions()
        await refresh_bridge_status()
        await load_me()
    else:
        page.update()


if __name__ == "__main__":
    ft.run(main)
