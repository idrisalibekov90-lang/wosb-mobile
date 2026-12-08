# WOSB CORP

Официальный мобильный клиент-приёмник **WOSB CORP** для десктопного ИИ-агента
**WOSB Code**. Он не запускает модель сам — он принимает отчёты, логи и
diff-изменения, которые агент на ПК отправляет через облачный сервер
[ai.wosb-chat.us.ci](https://ai.wosb-chat.us.ci).

## Что делает приложение
- **Подключение**: URL сервера (по умолчанию `https://ai.wosb-chat.us.ci`) и
  личный API-ключ `wosb-api//...`; сохраняются на телефоне, есть кнопка
  «Проверить связь».
- **Лента отчётов WOSB CORP**:
  - автоматический опрос `GET /api/corp/feed?since_id=...` каждые 4 секунды;
  - ручное обновление свайпом вниз (pull-to-refresh);
  - карточки: заголовок задачи, статус (Готово / Ошибка / В работе), папка,
    модель, время, мини-отчёт `summary`;
  - сворачиваемые шаги с подсветкой diff (зелёный/красный);
  - уведомление в приложении о новом отчёте;
  - кнопка «Очистить ленту» (`POST /api/corp/clear`).

## Как подключиться
1. Получите API-ключ `wosb-api//...` в профиле на https://ai.wosb-chat.us.ci.
2. В WOSB Code на ПК укажите тот же ключ и включите
   «Транслировать отчёты в WOSB CORP».
3. В приложении введите ключ и нажмите «Подключиться» — отчёты начнут приходить.

## Сборка APK
APK собирается в GitHub Actions: `.github/workflows/build-apk.yml` выполняет
`flet build apk`. Готовый файл доступен в Artifacts workflow и в
rolling-релизе `android-latest`.

Локально:
```bash
pip install -r requirements.txt
flet run main.py
# сборка (нужен Android SDK):
pip install "flet[all]"
flet build apk --yes
```

## Стек
Python 3 + Flet 1.x (Material 3, тёмная тема WOSB), `requests`.
Точка входа — `main.py`.

## Лицензия
MIT (см. `LICENSE`).
