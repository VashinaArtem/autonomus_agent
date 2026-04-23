# Architecture Plan: Autonomous Browser AI Agent

## 1) Цель и границы

Собрать автономного AI-агента, который управляет **видимым** браузером, решает многошаговые задачи по свободному тексту и работает с **persistent session** (пользователь логинится вручную, агент продолжает).

### Обязательные ограничения
- Нельзя хардкодить селекторы, URL, кнопки, готовые сценарии под тип задач.
- Нельзя передавать полный HTML страницы в LLM как основной источник контекста.
- Перед необратимыми действиями (delete/send/checkout/pay/submit) агент обязан спрашивать подтверждение.

### Не-цели (на этом этапе)
- Нет полного production hardening (distributed queues, autoscaling).
- Нет фокусa на высокую параллельность нескольких пользователей.
- Нет ручных сценариев “если почта — делай шаги 1..N”.

---

## 2) Ключевой принцип: не “тул на каждую кнопку”

Агенту **не нужны** инструменты вида `clickOrderButton`, `clickLoginButton`, `openInbox`.

Правильная модель:
- Есть универсальные инструменты (`observe_page`, `click_element`, `type_text`, `navigate`, `scroll`, `wait`, ...).
- `observe_page` возвращает компактную “карту” текущего экрана.
- Агент сам выбирает следующий шаг и какой элемент нажать по ID из карты.

Это сохраняет обобщаемость на новые сайты и новые задачи.

---

## 3) Рекомендуемый стек

- Язык: **Python 3.11+**
- Браузер: **Playwright**
- LLM: **Anthropic Claude** (Sonnet), tool calling + vision
- CLI/UX: **Rich + Typer** (или readline)
- Схемы/валидация: **Pydantic**

Почему так:
- Быстрый прототип, сильные async-библиотеки, удобные типы данных.
- Playwright стабилен на динамических SPA и поддерживает persistent context.

---

## 4) Высокоуровневая архитектура

1. **UI слой (CLI)**  
   Принимает задачу пользователя, показывает ход работы и tool calls.

2. **Agent Orchestrator**  
   Главный цикл observe -> reason -> act -> verify, ведение истории, лимиты шагов.

3. **Tool Executor**  
   Детерминированно исполняет tool calls в Playwright, возвращает структурированный результат.

4. **Browser Runtime**  
   Видимый Chromium, persistent session, вкладки/попапы/навигация.

5. **Safety Guard**  
   Политика подтверждений для необратимых действий, runtime-gate перед выполнением.

6. **Memory/Context Manager**  
   Сжатие истории, sliding window, контроль токен-бюджета.

7. **Telemetry/Eval**  
   Логи, трассировка шагов, метрики и replay для дебага и демо.

---

## 5) Модель восприятия страницы (контекст без overflow)

## Источник наблюдения: гибрид

1. **Accessibility snapshot**  
   Источник интерактивных сущностей (role/name/state, visibility, enabled).

2. **DOM metadata (ограниченно)**  
   Только полезные поля для действия: tag, aria-label, placeholder, short text.

3. **Screenshot (опционально/по триггеру)**  
   Для сложного layout или когда a11y-дерево недостаточно.

## Формат `observe_page` (пример)

```json
{
  "url": "https://mail.yandex.ru/inbox",
  "title": "Yandex Mail",
  "viewport": {"w": 1440, "h": 900},
  "elements": [
    {"id": 1, "role": "textbox", "name": "Поиск", "visible": true, "enabled": true},
    {"id": 2, "role": "link", "name": "Входящие", "visible": true, "enabled": true},
    {"id": 3, "role": "button", "name": "Удалить", "visible": true, "enabled": false}
  ],
  "hints": ["modal_open:false", "network_busy:false", "scroll_y:420"]
}
```

Важно:
- Эти `id` — **внутренние runtime ID нашего observe**, а не DOM id из HTML.
- Полный HTML не отправляется модели.

---

## 6) Набор инструментов (MVP-Lite)

1. `observe_page(include_screenshot: bool=false)`  
   Возвращает текущую карту страницы.

2. `click_element(element_id: int)`  
   Клик по интерактивному элементу из последнего observe.

3. `type_text(element_id: int, text: str, submit: bool=false)`  
   Фокус + ввод текста.

4. `navigate(url: str)`  
   Явный переход по URL.

5. `scroll(direction: "up"|"down", amount: int)`

6. `wait(seconds: float)`  
   Для динамики/загрузок/анимаций.

7. `extract_text(scope: "page"|"focused"|"selection", max_chars: int=4000)`  
   Targeted чтение текста без full HTML.

8. `ask_user(question: str)`  
   Запрос недостающей информации (не destructive).

9. `request_confirmation(action: str, preview: str)`  
   Обязательное подтверждение перед необратимыми действиями.

10. `task_complete(summary: str)`  
   Явное завершение.

---

## 7) Agent Loop (контракт выполнения)

1. Автоматически получить `observe_page` в начале шага.
2. Передать в LLM: system prompt + последние сообщения + текущий observe + инструменты.
3. Если модель вернула `tool_use` — выполнить инструменты последовательно (1-2 атомарных действия за итерацию).
4. Результаты добавить как `tool_result`.
5. Выполнить фазу `verify`: проверить, что ожидаемый эффект действительно произошел.
6. Повторять до `task_complete` или стоп-условия.

### Стоп-условия (обязательные)
- `max_steps` (например 40)
- `max_runtime_sec` (например 900)
- `max_consecutive_failures` (например 5)
- `max_retries_per_intent` (например 2-3), затем replan
- `token_budget_limit`

---

## 8) Security Layer (двойной контур)

### Контур A: prompt policy
В system prompt явно зафиксировать: перед delete/send/checkout/pay/submit всегда вызывать `request_confirmation`.

### Контур B: runtime policy
Даже если модель “забыла”, Tool Executor блокирует рискованные действия без подтверждения.

### Two-phase commit для destructive actions
1. Агент формирует превью действия (`intent`, `target`, `preview`).
2. Вызывает `request_confirmation(...)`.
3. Только после явного confirm выполняется финальный tool call.

Итог: безопасность не зависит только от “послушности” модели.

---

## 9) Error Recovery стратегия

Каждый инструмент возвращает:

```json
{
  "success": true,
  "error": null,
  "page_changed": true,
  "data": {}
}
```

При `success=false`:
- Агент видит понятную причину (не stacktrace, а actionable текст).
- Делает re-observe.
- Выбирает альтернативу: другой элемент, wait, scroll, switch_tab, ask_user.

Шаблон recovery:
- `click failed: element not visible` -> `observe_page` -> `scroll` -> `click`.
- `stale element` -> `observe_page` -> повторный выбор ID.
- `navigation timeout` -> `wait` -> `observe_page` -> fallback route.

---

## 10) Работа с dynamic content / popups / auth

- После действий, потенциально меняющих UI, предпочитать `wait` + `observe`.
- В `observe_page` добавлять признаки модалки/оверлея/loader.
- На MVP обрабатывать только базовые interrupt-сценарии: modal/dialog и re-login wall.
- Для авторизации:
  - Режим “manual login handshake”: агент просит пользователя авторизоваться.
  - После подтверждения пользователя — сохранение session state.

---

## 11) Context Management

Чтобы не переполнять контекст:
- Sliding window по последним шагам (например 8-12).
- Старые шаги -> краткая структурированная сводка.
- Ограничение длины `extract_text`.
- Скриншоты только по необходимости, не на каждом шаге.

Память агента:
- `task_goal`
- `confirmed_constraints` (что подтвердил пользователь)
- `progress_log` (что уже сделано)
- `pending_risks` (что требует подтверждения)

---

## 12) Что делать, если не указан сайт (“откуда заказывать”, “какая почта”)

Правило выбора источника:
1. Если сайт указан в задаче — использовать его.
2. Если открыт релевантный авторизованный сайт — продолжать там.
3. Если неоднозначно — `ask_user`.
4. Только если уместно, и без предположений о приватных данных, сделать web-навигацию и предложить вариант.

Нельзя прошивать в коде конкретные домены как единственный путь.

---

## 13) Наблюдаемость и формат демо

CLI должен показывать:
- текущий шаг и цель шага,
- вызываемый инструмент + аргументы,
- краткий результат (`success/fail`, что изменилось),
- когда требуется `ask_user`/`request_confirmation`.

Сохранять артефакты:
- JSONL-трейс всех шагов,
- скриншоты по шагам (при необходимости),
- финальный отчёт.

Это критично для отладки и записи видео.

---

## 14) Минимальный eval до реализации “вширь”

Сначала 1 домен, затем расширение.

Базовые сценарии:
1. Прочитать N последних писем и классифицировать.
2. Удалить спам только после подтверждения.
3. Сформировать финальный отчёт с проверяемыми пунктами.

Метрики:
- Task success rate
- Среднее число шагов
- Token usage
- Tool error rate
- Recovery success rate
- Кол-во safety-блокировок и корректных confirm

### Failure modes (обязательный чек-лист в eval)
- Агент “думает”, что действие выполнено, но UI не изменился.
- Cookie/consent modal перекрывает целевые элементы.
- Кнопка видима, но `disabled` до заполнения обязательных полей.
- Lazy load/infinite scroll прячет релевантные элементы ниже fold.
- Login wall/captcha требует паузы и `ask_user`.

---

## 15) Этапы реализации (без кода сейчас)

1. **Foundation**: Playwright runtime, session lifecycle, observe format.
2. **Core agent**: loop + tool calling + structured tool results.
3. **Safety**: prompt policy + runtime gate + confirmation UX.
4. **Recovery**: стандартные ошибки + retry patterns.
5. **Telemetry**: step logs, artifacts, replay.
6. **Demo readiness**: end-to-end сценарий на одном домене.

---

## 16) Критерии “готово”

- Агент решает многошаговую задачу без хардкода селекторов/маршрутов.
- Работает в видимом браузере, с reusable session.
- Необратимые действия всегда проходят через confirmation.
- Контекст не переполняется на длинных задачах.
- Есть понятный финальный отчёт и трассировка шагов.

