# Классовая структура программы

## Первая версия

CLI → адаптер Speaker Deck → нормализация слайдов → локальный JSON.

Сбор, нормализация и запись выполняются в одном процессе. Адаптер отвечает за особенности источника, нормализация — за порядок слайдов и общий формат, CLI — за входные параметры и запись результата. Контрольные примеры и контракт JSON описаны в [README](README.md).

Далее описана целевая архитектура для фоновой обработки. Redis, воркеры и обогащение относятся к последующим этапам.


Спецификация классов, их полей и взаимодействий для мульти-агентного парсера презентаций.
Основана на структуре проекта из `README.md`. Все классы сгруппированы по пакетам `src/`.

---

## 1. Общая схема взаимодействий

```
                       ┌──────────────┐
                       │   main.py    │  (CLI: parse, workers)
                       │ CliApp       │
                       └──────┬───────┘
                              │ создаёт и запускает
                              ▼
        ┌───────────────────────────────────────────────┐
        │                Orchestrator                    │
        │  (владеет TaskManager, Buffer, TaskPlanner)    │
        └───────┬───────────────────┬───────────────────┘
                │ put_subtasks      │ read/write state
                ▼                   ▼
        ┌───────────────────────────────────────────────┐
        │                    Buffer                      │
        │   QueueManager ── StateManager ── RedisClient  │
        └───┬───────────────┬──────────────┬────────────┘
            │ consume       │ state        │ intermediate
            ▼               ▼              ▼
     ┌────────────┐  ┌─────────────┐  ┌──────────────┐
     │ Collector  │  │ Normalizer  │  │ Enricher     │
     │  (N шт.)   │  │             │  │ (0–1)        │
     └─────┬──────┘  └──────┬──────┘  └──────┬───────┘
           │ Adapter        │                │ Tool
           ▼                │                ▼
     ┌────────────┐         │         ┌──────────────┐
     │  Adapter   │         │         │ OcrEngine,   │
     │ (slideshare│         │         │ VisionAnalyzer│
     │  generic…) │         │         └──────────────┘
     └─────┬──────┘         │
           │ RawData        │ Presentation
           ▼                ▼
     ┌───────────────────────────────────────────────┐
     │               StorageAgent                     │
     │        (владеет StorageBackend)                │
     └───────┬───────────────────────────────────────┘
             │ save
             ▼
     ┌────────────────┐
     │ StorageBackend │──► LocalStorage / S3Storage
     └────────────────┘
```

**Ключевой принцип:** агенты не знают друг о друге напрямую. Единственная точка
взаимодействия — `Buffer` (Redis). Каждый агент — потребитель и производитель
сообщений; типы сообщений описаны в `schemas/`.

---

## 2. Схемы данных (`src/schemas/`)

Это структуры-контейнеры (dataclasses / pydantic-модели). Только поля, без логики.

### `Task` (task.py)
Единица работы, проходящая через всю систему.

| Поле | Тип | Описание |
|---|---|---|
| `task_id` | `str` | UUID задания |
| `url` | `str` | Исходный URL презентации |
| `params` | `dict[str, Any]` | Доп. параметры (формат вывода, лимиты и т.п.) |
| `status` | `TaskStatus` | Текущий статус |
| `strategy` | `CollectionStrategy` | Стратегия сбора, выбранная оркестратором |
| `subtasks_total` | `int` | Сколько подзадач создано |
| `subtasks_done` | `int` | Сколько выполнено |
| `enrichment_needed` | `bool` | Флаг включения обогатителя |
| `error` | `str \| None` | Последняя ошибка (для retry/очереди ошибок) |
| `created_at` | `datetime` | Время создания |
| `updated_at` | `datetime` | Время последнего обновления |

### `TaskStatus` (task.py)
Enum: `PENDING`, `COLLECTING`, `NORMALIZING`, `ENRICHING`, `STORING`, `DONE`, `FAILED`.

### `CollectionStrategy` (task.py)
Результат первичного анализа оркестратора.

| Поле | Тип | Описание |
|---|---|---|
| `platform` | `str` | Идентификатор платформы (`slideshare`, `generic`, …) |
| `content_type` | `ContentType` | `HTML`, `IMAGES`, `EMBED`, `MIXED` |
| `adapters` | `list[str]` | Какие адаптеры применить |
| `max_subtasks` | `int` | Ограничение параллелизма |
| `needs_js` | `bool` | Требуется ли браузер (динамическая страница) |

### `SubTask` (task.py)
Элемент очереди для сборщиков.

| Поле | Тип | Описание |
|---|---|---|
| `subtask_id` | `str` | UUID подзадачи |
| `task_id` | `str` | Ссылка на родительское задание |
| `kind` | `SubTaskKind` | `PAGE`, `IMAGE`, `METADATA`, `ASSET` |
| `url` | `str` | Целевой URL |
| `attempt` | `int` | Номер попытки (для retry) |
| `priority` | `int` | Приоритет в очереди |

### `RawData` (raw_data.py)
Сырой результат работы сборщика.

| Поле | Тип | Описание |
|---|---|---|
| `subtask_id` | `str` | Ссылка на подзадачу |
| `task_id` | `str` | Ссылка на задание |
| `html` | `str \| None` | Исходный HTML |
| `screenshots` | `list[str]` | Пути/URL скриншотов |
| `images` | `list[str]` | Пути/URL изображений слайдов |
| `metadata` | `dict[str, Any]` | Заголовок, автор, описание и т.п. |
| `attachments` | `list[str]` | Вложенные файлы (PDF, PPTX…) |
| `source_url` | `str` | Откуда собрано |
| `collected_at` | `datetime` | Время сбора |

### `Presentation` (presentation.py)
Единая нормализованная структура — финальный продукт системы.

| Поле | Тип | Описание |
|---|---|---|
| `task_id` | `str` | Ссылка на задание |
| `title` | `str` | Название презентации |
| `author` | `str \| None` | Автор |
| `source_url` | `str` | Исходный URL |
| `slides` | `list[Slide]` | Упорядоченный список слайдов |
| `completeness` | `float` | Оценка полноты 0.0–1.0 (считает Нормализатор) |
| `format` | `OutputFormat` | `JSON`, `MARKDOWN`, `PPTX` |

### `Slide` (slide.py)

| Поле | Тип | Описание |
|---|---|---|
| `order` | `int` | Порядковый номер (1-based) |
| `title` | `str \| None` | Заголовок слайда |
| `content` | `str` | Текст слайда |
| `images` | `list[str]` | Изображения слайда |
| `notes` | `str` | Заметки докладчика |
| `ocr_text` | `str \| None` | Текст, распознанный обогатителем |

---

## 3. Буфер отказоустойчивости (`src/buffer/`)

Обёртка над Redis. Все агенты общаются только через него.

### `Buffer` (buffer/__init__.py)
Фасад, объединяющий очередь, состояние и клиент. Один экземпляр на процесс,
создаётся в `main.py`/workers и передаётся агентам.

| Поле | Тип | Описание |
|---|---|---|
| `client` | `RedisClient` | Низкоуровневое соединение |
| `queues` | `QueueManager` | Работа с очередями |
| `state` | `StateManager` | Работа с состоянием заданий |

| Метод | Описание |
|---|---|
| `push_subtask(sub: SubTask)` | Положить подзадачу в очередь сборщиков |
| `pop_subtask(timeout)` | Забрать подзадачу (блокирующе), с heartbeat |
| `push_raw(data: RawData)` | Записать сырой результат |
| `pop_raw(task_id)` | Забрать сырые данные для нормализации |
| `push_presentation(p: Presentation)` | Отдать результат хранителю |
| `pop_presentation()` | Забрать результат (для StorageAgent) |
| `push_error(task_id, reason)` | Отправить задание в очередь ошибок |
| `heartbeat(agent_id, role)` | Отметка «агент жив» (TTL-ключ) |

### `RedisClient` (redis_client.py)
Тонкая обёртка над библиотекой redis: подключение, сериализация JSON, retry при
потере связи.

| Поле | Тип | Описание |
|---|---|---|
| `host`, `port`, `db`, `password` | `str/int` | Параметры подключения (из `configs/redis.yaml`) |
| `_connection` | `redis.Redis` | Лениво создаваемое соединение |

| Метод | Описание |
|---|---|
| `connect()` | Установить соединение |
| `get(key) / set(key, value, ttl)` | Чтение/запись JSON-значения |
| `rpush(key, value) / blpop(key, timeout)` | Списковые операции для очередей |
| `delete(key)` | Удалить ключ |
| `exists(key)` | Проверка наличия ключа |

### `QueueManager` (queues.py)
Логика очередей поверх Redis-списков.

| Поле (константы имён ключей) | Описание |
|---|---|
| `QUEUE_SUBTASKS` | Очередь подзадач для сборщиков |
| `QUEUE_RAW` | Поток сырых данных к нормализатору |
| `QUEUE_PRESENTATION` | Поток результата к хранителю |
| `QUEUE_ERRORS` | Очередь ошибок |

| Метод | Описание |
|---|---|
| `enqueue(queue, payload)` | Добавить сообщение |
| `dequeue(queue, timeout)` | Забрать сообщение (блокирующе) |
| `requeue(payload)` | Вернуть подзадачу при падении агента |
| `size(queue)` | Длина очереди (для мониторинга) |

### `StateManager` (state.py)
Состояние заданий и работоспособность агентов.

| Поле (константы префиксов) | Описание |
|---|---|
| `KEY_TASK` | Префикс ключа состояния задания `task:{id}` |
| `KEY_HEARTBEAT` | Префикс `heartbeat:{agent_id}` |
| `KEY_ATTEMPTS` | Счётчик попыток `attempts:{task_id}` |

| Метод | Описание |
|---|---|
| `create_task(task: Task)` | Сохранить новое задание |
| `load_task(task_id) -> Task` | Прочитать задание |
| `update_status(task_id, status)` | Сменить статус |
| `increment_done(task_id)` | Увеличить счётчик выполненных подзадач |
| `is_complete(task_id) -> bool` | Все ли подзадачи выполнены |
| `is_agent_alive(agent_id) -> bool` | Проверка heartbeat (TTL) |
| `register_agent(agent_id, role)` | Регистрация агента |

---

## 4. Агенты (`src/agents/`)

### `Agent` (agents/base.py) — абстрактный базовый класс
Общая обвязка: цикл обработки сообщений, heartbeat, обработка ошибок.

| Поле | Тип | Описание |
|---|---|---|
| `agent_id` | `str` | Уникальный id экземпляра |
| `role` | `str` | `orchestrator / collector / normalizer / enricher / storage` |
| `buffer` | `Buffer` | Точка связи с миром |
| `config` | `AgentConfig` | Персональные настройки из `configs/agents.yaml` |
| `_running` | `bool` | Флаг активного цикла |

| Метод | Описание |
|---|---|
| `run()` | Главный цикл: heartbeat + обработка сообщений |
| `handle(payload)` | **abstract** — обработка одного сообщения |
| `stop()` | Корректная остановка |
| `_report_error(task_id, exc)` | Отправка ошибки в `QUEUE_ERRORS` + requeue |

### `Collector(Agent)` (collector.py)
Собирает сырые данные. Экземпляров — N, работают параллельно.

| Поле | Тип | Описание |
|---|---|---|
| `adapters` | `dict[str, Adapter]` | Реестр адаптеров платформ |
| `browser` | `BrowserTool \| None` | Лениво создаваемый браузер (для JS-страниц) |

| Метод | Описание |
|---|---|
| `handle(sub: SubTask)` | Выбрать адаптер по стратегии, собрать данные |
| `_collect_static(sub)` | Сбор через HTTP + HtmlParser |
| `_collect_dynamic(sub)` | Сбор через BrowserTool (рендер JS) |
| `_download_assets(urls)` | Скачивание изображений/вложений |

Взаимодействие: `QUEUE_SUBTASKS → Collector → (Adapter, BrowserTool) → QUEUE_RAW`.

### `Normalizer(Agent)` (normalizer.py)
Приводит сырые данные к `Presentation`, оценивает полноту.

| Поле | Тип | Описание |
|---|---|---|
| `completeness_threshold` | `float` | Порог «данных достаточно» (из конфига) |

| Метод | Описание |
|---|---|
| `handle(task_id)` | Собрать все RawData задания → Presentation |
| `_merge_raw(items) -> Presentation` | Слияние и сортировка слайдов |
| `_evaluate(pres) -> float` | Оценка полноты (есть ли тексты, картинки) |

Взаимодействие: `QUEUE_RAW → Normalizer → Buffer.state` (решение об обогащении).

### `Enricher(Agent)` (enricher.py)
Включается оркестратором при неполных данных.

| Поле | Тип | Описание |
|---|---|---|
| `ocr` | `OcrEngine` | Распознавание текста |
| `vision` | `VisionAnalyzer` | Визуальный анализ изображений |
| `max_images_per_slide` | `int` | Ограничение расходов |

| Метод | Описание |
|---|---|
| `handle(pres: Presentation)` | Найти «бедные» слайды и дополнить их |
| `_enrich_slide(slide: Slide) -> Slide` | OCR + vision для одного слайда |

Взаимодействие: получает `Presentation` через отдельную очередь, работает с
`OcrEngine` и `VisionAnalyzer`.

### `StorageAgent(Agent)` (storage_agent.py)
Финальная точка: сохраняет результат.

| Поле | Тип | Описание |
|---|---|---|
| `backend` | `StorageBackend` | Выбранное хранилище (local или s3) |
| `renderers` | `dict[OutputFormat, Renderer]` | JSON / Markdown / PPTX |

| Метод | Описание |
|---|---|
| `handle(pres: Presentation)` | Отрендерить и сохранить, закрыть задание |
| `_close_task(task_id)` | Статус `DONE` в StateManager |

---

## 5. Оркестратор (`src/orchestrator/`)

### `Orchestrator(Agent)` (orchestrator.py)
Верхний управляющий уровень.

| Поле | Тип | Описание |
|---|---|---|
| `manager` | `TaskManager` | Учёт активных заданий |
| `planner` | `TaskPlanner` | Формирование стратегии и подзадач |
| `supervisor` | `Supervisor` | Контроль живости агентов |

| Метод | Описание |
|---|---|
| `submit(url, params) -> Task` | Принять задание от пользователя |
| `handle(event)` | Реакция на события: «сбор закончен», «данных мало», «ошибка» |
| `_on_collection_done(task_id)` | Запуск нормализатора / проверка полноты |
| `_on_insufficient(task_id)` | Включение обогатителя |
| `_on_retry(task_id)` | Повторная попытка (лимит из конфига) |

### `TaskManager` (manager.py)
Реестр заданий в памяти процесса оркестратора.

| Поле | Тип | Описание |
|---|---|---|
| `_tasks` | `dict[str, Task]` | Активные задания |
| `_max_attempts` | `int` | Лимит повторов |

| Метод | Описание |
|---|---|
| `create(url, params) -> Task` | Новое задание + запись в StateManager |
| `get(task_id) -> Task` | Доступ к заданию |
| `mark_done(task_id) / mark_failed(task_id)` | Финализация |

### `TaskPlanner` (planner.py)
Первичный анализ и декомпозиция.

| Поле | Тип | Описание |
|---|---|---|
| `adapter_registry` | `dict[str, Adapter]` | Для определения платформы |

| Метод | Описание |
|---|---|
| `detect_platform(url) -> str` | Сопоставление URL с известными адаптерами |
| `build_strategy(url) -> CollectionStrategy` | Платформа + тип контента + потребность в JS |
| `split_task(task) -> list[SubTask]` | Декомпозиция на подзадачи (страницы, картинки, метаданные) |

### `Supervisor` (supervisor.py)
Следит за работоспособностью агентов через heartbeat-ключи.

| Поле | Тип | Описание |
|---|---|---|
| `interval` | `float` | Период проверки |
| `grace_period` | `float` | Сколько ждать мёртвого агента до requeue |

| Метод | Описание |
|---|---|
| `check_all() -> list[str]` | Список мёртвых агентов |
| `reassign_work(dead_agent_id)` | Вернуть «зависшие» подзадачи в очередь |

---

## 6. Инструменты (`src/tools/`)

Тонкие классы-утилиты без знания об агентах.

### `BrowserTool` (browser.py)
| Поле | `headless: bool`, `timeout: float`, `_driver` |
|---|---|
| Методы | `open(url) -> str (html)`, `screenshot(url) -> path`, `scroll_and_collect() -> list[str]`, `close()` |

### `HtmlParser` (html_parser.py)
| Поле | `slide_selectors: dict[str, str]` (из `configs/sources.yaml`) |
|---|---|
| Методы | `parse(html) -> ParseResult`, `extract_metadata(html) -> dict`, `extract_images(html) -> list[str]`, `extract_slide_texts(html) -> list[str]` |

### `OcrEngine` (ocr.py)
| Поле | `language: str`, `engine_name: str` |
|---|---|
| Методы | `recognize(image_path) -> str`, `recognize_batch(paths) -> list[str]` |

### `VisionAnalyzer` (vision.py)
| Поле | `model_name: str`, `api_key: str`, `max_tokens: int` |
|---|---|
| Методы | `describe(image_path) -> str`, `extract_structure(image_path) -> dict` (график/схема/текст) |

---

## 7. Адаптеры платформ (`src/adapters/`)

### `Adapter` (adapters/base.py) — абстрактный базовый класс
| Поле | Тип | Описание |
|---|---|---|
| `platform` | `str` | Идентификатор (`slideshare`, …) |
| `url_patterns` | `list[str]` | Шаблоны для `matches()` |

| Метод | Описание |
|---|---|
| `matches(url) -> bool` | Относится ли URL к платформе |
| `plan(url) -> list[SubTask]` | Какие подзадачи нужны для этой платформы |
| `extract(raw: RawData) -> RawData` | Достать слайды/метаданные из сырых данных |

Наследники: `GenericAdapter` (универсальный, платформа по умолчанию),
`SlideShareAdapter`, `SpeakerDeckAdapter`, `GoogleSlidesAdapter`, `PreziAdapter`.
Каждый переопределяет `plan()` и `extract()`; реестр адаптеров собирается
фабрикой `create_registry(configs/sources.yaml)`.

---

## 8. Хранилища (`src/storage/`)

### `StorageBackend` (base) — абстрактный класс
| Метод | Описание |
|---|---|
| `save(name, content: bytes) -> str` | Сохранить файл, вернуть путь/URL |

### Наследники
- `LocalStorage` — поле `base_dir: Path`; сохраняет в файловую систему.
- `S3Storage` — поля `bucket: str`, `prefix: str`, `_client`; сохраняет в S3-совместимое хранилище.

### `Renderer` (storage/renderers.py)
Форматирование `Presentation` перед сохранением.
| Метод | Описание |
|---|---|
| `render(pres: Presentation) -> bytes` | **abstract** |
Наследники: `JsonRenderer`, `MarkdownRenderer`, `PptxRenderer`.

---

## 9. Конфигурация и точка входа

### `AppConfig` (config.py)
Единая точка загрузки `configs/*.yaml` и `.env`.
| Поле | Тип |
|---|---|
| `redis` | `RedisConfig` (host, port, db, password) |
| `agents` | `AgentsConfig` (роли, лимиты, `completeness_threshold`, `max_attempts`) |
| `sources` | `SourcesConfig` (селекторы, шаблоны URL адаптеров) |
| `storage` | `StorageConfig` (тип: local/s3, путь, бакет) |

Метод: `load(paths) -> AppConfig` (классовый).

### `CliApp` (main.py)
Точка входа. Только сборка графа объектов и запуск.
| Метод | Описание |
|---|---|
| `run_parse(url, params, workers)` | Создаёт `Buffer`, `Orchestrator`, отправляет задание, ждёт результат |
| `run_worker(role)` | Создаёт `Buffer` + агент нужной роли, запускает `run()` |

### `WorkerLauncher` (workers/start_*.py)
Тонкие скрипты: читают `AppConfig`, создают N агентов роли, поднимают heartbeat.

---

## 10. Поток данных (сводка)

1. `CliApp.run_parse` → `Orchestrator.submit(url)` → `TaskManager.create` → запись в Redis (`StateManager`).
2. `TaskPlanner.build_strategy` + `split_task` → `QueueManager.enqueue(QUEUE_SUBTASKS, sub)` × N.
3. N × `Collector.run()`: `dequeue` → `Adapter.plan/extract` → при `needs_js` — `BrowserTool` → `push_raw`.
4. `Normalizer`: собирает все `RawData` задания → `Presentation` → `completeness`.
5. Оркестратор: `completeness < threshold` ? → `Enricher` (OCR/Vision) : → очередь хранения.
6. `StorageAgent`: `Renderer.render` → `StorageBackend.save` → `mark_done`.

## 11. Отказоустойчивость

- Каждый агент пишет heartbeat-ключ с TTL → `Supervisor.check_all` находит мёртвых.
- Падение агента: недобработанное сообщение возвращается через `QueueManager.requeue`.
- Исчерпание попыток (`attempts > max_attempts`) → `push_error` в `QUEUE_ERRORS`.
- Redis — единственный носитель состояния: перезапуск любого агента не теряет задание.
