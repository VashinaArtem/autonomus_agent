# MVP Features V2 (Phase 2)

Этот файл содержит улучшения, которые полезно внедрять после стабильного MVP-Lite.

## 1) Расширенные tools

1. `wait_for_change(timeout_ms: int=5000)`  
   Ожидание детектируемого изменения UI/DOM после действия.

2. `press_key(key: str)`  
   Универсальный fallback для Enter/Escape/Tab и горячих клавиш.

3. `switch_tab(target: "newest"|"previous"|int)`  
   Явная поддержка multi-tab/popup потоков.

4. `request_confirmation(action: str, risk: "low"|"medium"|"high", preview: str)`  
   Расширенная версия подтверждения с risk-tiering.

## 2) Усиление Agent Loop

1. **Postcondition per step**  
   Перед действием агент формулирует `expected_outcome`.

2. **Loop detector**  
   Анализ повторяющихся action traces; при зацикливании — replan, затем `ask_user`.

3. **Строгий verify с expected_outcome**  
   Проверка эффекта шага относительно заявленного ожидания.

## 3) Расширенный interrupt handling

- Централизованная обработка событий Playwright: `popup`, `dialog`, `download`, `framenavigated`, `pageerror`.
- Любой interrupt превращается в сигнал для следующего шага reasoning.

## 4) Контекст и токены

1. **Relevance ranking (top-K)**  
   Ранжирование элементов из `observe_page` по цели и отправка в LLM только top-K.

2. **State hash deduplication**  
   Не отправлять повторно идентичный `PageState`.

3. **Batched summarize**  
   Обработка длинных списков (письма/вакансии/товары) батчами по 10-20 с последующей сводкой.

## 5) Observability V2

- Structured telemetry: JSONL + Pino/OpenTelemetry.
- Поля: `run_id`, `step_id`, `intent`, `tool`, `args`, `result`, `expected_outcome`, `verified`, `risk_level`.

## 6) Расширенный eval

- Кейсы с iframe/new-tab/popup потоками.
- Кейсы с прерыванием из-за captcha/2FA.
- Проверка устойчивости при динамической смене layout.
