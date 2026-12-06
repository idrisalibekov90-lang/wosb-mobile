# WOSB Mobile

Отдельное мобильное приложение на **Python + Flet** для WOSB AI, повторяющее интерфейс
десктопного агента **WOSB Code**: тёмный графитовый фон `#0d0f12`, карточки `#14171c`,
акцент `#e05a36`.

## Возможности
- **Авторизация по API-ключу** `wosb-api//...` (без пароля): ключ проверяется через
  `GET https://ai.wosb-chat.us.ci/api/v1/me` с `Authorization: Bearer <ключ>` и сохраняется
  локально (`page.client_storage`, на Flet 1.x — автоматический fallback на `SharedPreferences`).
- **Синхронизация сессий с сайтом и ПК**: список «СЕССИИ» из `GET /api/chats`, сообщения из
  `GET /api/chats/<id>/messages`, отправка в `/api/v1/chat/completions` с `chat_id`, статус моста
  из `/api/bridge/status`, передача файлов через `/api/bridge/send`.
- **Интерфейс в стиле WOSB Code**: выдвижная панель с «+ Новый чат», рабочей папкой, «СЕССИИ» и
  «Настройки API»; шапка с моделью, счётчиком `Шаг X/40` и тумблером «С подтверждением»;
  нижняя панель с `@`-прикреплением файла и `Undo`; блоки кода с кнопкой копирования.
- **Файлы с телефона**: `ft.FilePicker` — прикрепить содержимое к сообщению или отправить на сервер/ПК.

## Запуск
```bash
pip install -r requirements.txt
flet run main.py
```

## Сборка APK
APK собирается в GitHub Actions: `.github/workflows/build-apk.yml` выполняет `flet build apk`.
Готовый `.apk` доступен в Artifacts workflow и в rolling-релизе `android-latest`.

```bash
pip install "flet[all]"
flet build apk --yes
```

## Структура
```
main.py            # приложение: API-клиент, хранение ключа, чат, сессии, файлы
requirements.txt
pyproject.toml     # метаданные flet build
.github/workflows/build-apk.yml
```
