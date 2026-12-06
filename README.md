# WOSB Mobile

Отдельное мобильное приложение на **Python + Flet** для WOSB AI в спокойном тёмном стиле Groq
(графитовый фон `#0d0f12`, карточки `#14171c`, акцент `#e05a36`).

## Возможности
- **Вход и регистрация** по логину/паролю напрямую к `https://ai.wosb-chat.us.ci`
  (`/api/auth/login`, `/api/auth/register`). Сессия и `api_key` сохраняются в хранилище приложения
  (`page.client_storage`, на Flet 1.x — автоматический fallback на `SharedPreferences`).
- **Чат и WOSB CLI в телефоне**: список моделей (`GET /api/v1/models`), потоковые ответы
  (`POST /api/v1/chat/completions`, `stream: true`), блоки кода с кнопкой копирования в 1 клик.
- **Файлы с телефона**: `ft.FilePicker` для выбора любого файла — прикрепить содержимое к сообщению
  или отправить на сервер/ПК через `/api/bridge/send`.

## Запуск
```bash
pip install -r requirements.txt
flet run main.py
```

## Сборка APK
APK собирается в GitHub Actions: `.github/workflows/build-apk.yml` выполняет `flet build apk`.
Готовый `.apk` доступен в Artifacts workflow и в rolling-релизе `android-latest`.

Локально (нужен Android SDK):
```bash
pip install "flet[all]"
flet build apk --yes
```

## Структура
```
main.py            # всё приложение: API-клиент, хранение сессии, чат, файлы
requirements.txt
pyproject.toml     # метаданные flet build
.github/workflows/build-apk.yml
```
