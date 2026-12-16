# MLOps · ДЗ 3 · Агент поддержки NimbusDesk

**Valentin** · Реализация с помощью Codex. Модель и тесты запускались локально на RTX 5080.

Видеодемонстрация https://drive.google.com/file/d/13ix7qFi19J_CyXTMMHjsxMnJ6krx6h7j/view?usp=drive_link

Агент отвечает по документации, проверяет тариф и состояние сервисов через HTTP, запоминает предпочтения и создаёт обращение после подтверждения. Тематический фильтр работает на CPU до обращения к Qwen.

[Отчёт](reports/REPORT.md) · [Живая демонстрация](reports/DEMO.md) · [Протокол](reports/experiment.md) · [Результаты](artifacts/hw3-support/) · [Архитектура](#архитектура) · [Гарды](#гарды) · [Задержки](#задержки-без-гардов-и-с-ними)

**Решение по эксперименту** — оставить `baseline`. Обе версии прошли по 48 из 48 выданных и по 24 из 24 авторских попыток. Гибридный поиск не увеличил число успешных сценариев. [Ручная сверка](reports/REPORT.md#ручная-сверка-судьи) охватила 8 из 12 сохранённых ответов. Для остальных четырёх получены оценки других ответов.

| Что проверить | Где посмотреть |
|---|---|
| Версии и повторные прогоны | [Конфигурации](config/settings.toml) · [Манифест](artifacts/hw3-support/manifest.json) · [Команды запуска](#повтор-эксперимента) |
| Проверки и управляемые сбои | [Тесты](tests/) · [122 результата](artifacts/hw3-support/tests/junit.xml) · [21 проверка сбоев и ограничений](artifacts/hw3-support/faults/outcomes.jsonl) |
| Качество ответов | [144 попытки](artifacts/hw3-support/eval/attempts.jsonl) · [264 шага](artifacts/hw3-support/eval/steps.jsonl) · [Оценки](artifacts/hw3-support/eval/reviews.jsonl) |
| Наблюдаемость и нагрузка | [Четыре трассы Phoenix](artifacts/hw3-support/traces/) · [90 запросов](artifacts/hw3-support/load/requests.jsonl) · [Сводка](artifacts/hw3-support/load/summary.json) |
| Выпуск | [Проверка с Qwen](artifacts/hw3-support/repro/smoke.jsonl) · [Откат без потери диалога](artifacts/hw3-support/release/rollback.jsonl) |

## Проверка без GPU

Для клонирования ветки с решением выполните в Bash.

```bash
git clone --branch hw3 --single-branch https://github.com/Valanatos/mlops.git
cd mlops
```

Если скачали ZIP, распакуйте его и перейдите в каталог с `Makefile`. Для проверки данных и пересчёта результатов достаточно Linux или WSL 2, Python 3.11+ и GNU Make.

```bash
python3 tools/validate_data.py
make verify-evidence
make tables
```

Валидатор проверяет исходный набор. Вторая команда сверяет контрольные суммы, пересчитывает метрики, проверяет связи трасс с запросами и сравнивает таблицы с отчётом. Третья выводит таблицы. В строке `Review coverage` указано, сколько ручных оценок можно сопоставить с ответами из эксперимента.

Для запуска тестов нужен Docker с Compose v2 и доступ к образам и пакетам при первой сборке. Команда `make test` создаёт отдельный стенд с имитатором и удаляет его после проверки. Ключи внешних сервисов не нужны.

## Запуск с локальной моделью

Нужны curl, NVIDIA GPU и Linux-контейнеры с доступом к GPU. Проверено на RTX 5080 с 16 ГБ VRAM и 64 ГБ RAM. На старте свободно около 12 ГиБ VRAM. При первом запуске скачиваются образы и около 5,7 ГБ [весов](config/models.json). Токены четырёх тестовых пользователей и пароли генерируются в `.env` по [образцу](.env.example).

```bash
make up CONFIG=baseline
make health
make seed
make smoke
make chat
```

Спросите в чате, можно ли загрузить файл размером 1200 МиБ. Для пользователя `alice` ожидается лимит Team 1024 МиБ со ссылкой на `upload_limits v2`. Для выхода введите `/exit`.

Команда `make chat` открывает диалог за `alice` из Aurora (Team, eu). Для входа за `boris` из Borealis (Business, us) выполните `python3 ops/cli.py --user boris`. [Один вопрос о T200](reports/DEMO.md#один-вопрос-разные-права) демонстрирует разницу в правах доступа.

[API](http://127.0.0.1:8080/docs) · [Готовность](http://127.0.0.1:8080/health) · [Phoenix](http://127.0.0.1:6006/)

Сервисы доступны только на локальном компьютере. Модель доступна внутри сети Docker, `make probe` проверяет её из runner. Phoenix открывается локально без пароля. Используйте учебные данные. Профиль `local-gpu` запускает Qwen3-4B-Instruct-2507-FP8 с потоком и вызовом функций, окно 8192 токена. Поиск использует E5 на CPU.

- `make up CONFIG=candidate` включает гибридный поиск. `make up CONFIG=baseline` возвращает векторный.
- `make seed` сохраняет существующие заявки. `make down` останавливает сервисы, оставляя тома и `.env`.
- **`make clean` удаляет данные проекта Compose**, включая чаты, память, заявки и трассы. Локальные веса остаются. Следующий `make up` загрузит исходные данные.

## Архитектура

[CLI](ops/cli.py) отправляет запрос [агенту FastAPI](nimbus/agent.py) и получает события по SSE. На хосте открыты только агент и Phoenix. Модель, API поддержки и база данных доступны внутри сети [Docker Compose](compose.yaml).

![Архитектура NimbusDesk. Агент связывает CLI с Qwen, API поддержки, PostgreSQL и Phoenix.](reports/architecture.svg)

Например, для вопроса «Можно ли нам загрузить 1200 МиБ?» агент запрашивает тариф через `get_account`, а лимит находит через `search_knowledge` в актуальной документации. Для Team получается 1200 − 1024 = **176 МиБ сверх лимита**. Оба источника можно проверить в [Phoenix](http://127.0.0.1:6006/) по ID запроса из CLI.

## Гарды

[Фильтр на CPU](nimbus/guards.py) проверяет сообщение до очереди Qwen. На посторонние вопросы («Кто такой Фидель Кастро?») агент отвечает без модели. Запрос на загрузку файла («Не загружается файл „Биография Кастро.pdf“») проходит к проверке сервиса загрузки.

![Схема гардов. После проверки доступа и темы запрос может завершиться без GPU. Для генерации агент ограничивает бюджет, проверяет инструменты и текст перед выдачей.](reports/guardrails.svg)

- [Квоты](nimbus/limits.py) допускают 20 сообщений в минуту на пользователя и 80 на организацию. Пользователь может отправить 5 сообщений подряд. Команда `/new` не сбрасывает лимит. При HTTP 429 клиент показывает время ожидания.
- В очереди приоритет получает пользователь с меньшим числом занятых слотов. [На один запрос](config/settings.toml) даётся 30 секунд, до 4 вызовов модели и до 5 вызовов инструментов.
- Модель может подготовить черновик заявки. Для отправки нужна команда `/confirm`. Сервер проверяет владельца, редакцию и содержимое черновика.

Агент не сохраняет отклонённое сообщение в истории. Перед отправкой [проверяет ответ](nimbus/agent.py) на утечки и сверяет ссылки, номера, статусы и организацию. Это может задержать первый текст.

При проверке тарифа сервер отличает предположение от данных аккаунта. Прямой запрос с названием тарифа получает ответ по результату `get_account`. [Проверка с историей для Alice и вторым аккаунтом Boris](artifacts/hw3-support/protection/replays.jsonl).

[Повтор 15 сообщений Boris](artifacts/hw3-support/protection/replays.jsonl) показывает, как агент получает статус обращения из API и диагностирует проблему с загрузкой файла. Предыдущий черновик остаётся без изменений. Для повтора с обеими конфигурациями используйте команды `make extra` из раздела [«Повтор эксперимента»](#повтор-эксперимента).

### Точность фильтра

[Фильтр](bench/train_topics.py) использует логистическую регрессию поверх E5 на CPU. В [наборе](bench/topics.py) 1539 обучающих сообщений, 120 калибровочных и 240 контрольных. [Веса и пороги](config/topic.json) можно воспроизвести командой `make train-topics RUN_ID=topic-repeat` и сверить через `cmp config/topic.json artifacts/topic-repeat/protection/topic.json`.

| Выборка | Отклонено посторонних | Ошибочно остановлено полезных | p95 маршрутизации, мс |
|---|---:|---:|---:|
| [240 сообщений](artifacts/hw3-support/protection/holdout.jsonl) | 120/120 | 0/120 | 3,7 |
| [200 дополнительных](artifacts/hw3-support/protection/fresh.jsonl) | 98/100 | 0/100 | 4,0 |

Запрос на уточнение считается остановкой. На дополнительной выборке фильтр пропустил вопросы о сборке шкафа и настольном теннисе. Обе выборки синтетические и уже использовались для регрессии.

[Проверка гардов в CLI](reports/DEMO.md#ручная-проверка-гардов-из-консоли) · [ответы CLI и записи сервера](artifacts/hw3-support/protection/cli.json) · [трассы Phoenix](artifacts/hw3-support/protection/phoenix.json)

## Задержки без гардов и с ними

| Трафик | Запросы в каждом режиме | p95 без входной защиты, мс | p95 с защитой, мс | Вызовы Qwen без / с | Токены без / с |
|---|---:|---:|---:|---:|---:|
| Поддержка без фона | 30 | 711,3 | 722,9 | 30 / 30 | 26210 / 26210 |
| Поддержка с фоном | 30 | 1069,3 | 803,6 | 30 / 30 | 26210 / 26210 |
| Посторонние вопросы | 50 | 2134,0 | 76,6 | 100 / 0 | 99310 / 0 |

На 50 посторонних запросах входная защита сэкономила 100 вызовов Qwen и 99310 токенов относительно контроля. На 25 запросов сервер вернул HTTP 429, на остальные 25 ответил локально. При добавлении фона p95 полезных запросов изменилась на 50,3% в контрольном режиме и на 11,2% с защитой.

В [контроле](artifacts/hw3-support/protection/control/mixed.jsonl) отключён тематический фильтр и увеличен запас сообщений с 5 до 20. В [обычном режиме](artifacts/hw3-support/protection/guarded/mixed.jsonl) включены обе проверки. Права доступа и подтверждения действуют всегда. В каждом режиме три прогрева, затем пять блоков по 22 запроса. Время включает отказы. [Методика](bench/mixed.py) · [критерии](bench/guard_report.py) · [результаты](artifacts/hw3-support/protection/summary.json).

## Повтор эксперимента

На запущенном стенде выполните блок в Bash. Для воспроизведения с идентификатором коммита используйте клон Git. В распакованном ZIP новые запуски получают метку `archive`. Каждый запуск пишется в отдельный каталог. Серия `hw3-support` защищена от перезаписи. На время замеров оставьте GPU свободной от других задач.

```bash
export RUN_ID=repeat-$(date +%Y%m%d-%H%M%S)
make probe
make smoke
make eval CONFIG=baseline
make eval CONFIG=candidate
make judge
python3 -m bench.audit "$RUN_ID"
choice=$(python3 -c 'from pathlib import Path; import os,json; print(json.loads((Path("artifacts")/os.environ["RUN_ID"]/"eval/summary.json").read_text())["decision"]["choice"])')
if [[ $choice == baseline || $choice == candidate ]]; then
  for n in 1 4 8; do make load CONFIG="$choice" CONCURRENCY="$n"; done
  make burst CONFIG="$choice" CONCURRENCY=8
  python3 -m bench.stats "$RUN_ID"
fi
make rollback CONFIG=baseline
make extra CONFIG=baseline
make extra CONFIG=candidate
export PROJECT=nimbus3 ENV_FILE=.env CONFIG=baseline
bash ops/compose.sh run --rm --no-deps -T --user "$(id -u):$(id -g)" runner python -m bench.selfcheck
make guard-check CONFIG=baseline
make guard-mix CONFIG=baseline
python3 -m bench.guard_traces "$RUN_ID"
python3 -m bench.evidence "$RUN_ID" --phoenix
```

Результаты появятся в `artifacts/$RUN_ID/`. При `blocked` выпуск остановлен. Для приложенной серии `make tables` выводит таблицы, `make review` создаёт локальную форму `.local/review.html`. Для нового запуска используйте `python3 -m bench.evidence "$RUN_ID" --review`.
