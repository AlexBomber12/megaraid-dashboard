# Журнал проверки 18.12.2026

## Происхождение и границы

Начальный каталог задачи пуст, git status вернул «not a git repository». По origin ранее существовавшей копии от 12 декабря найден AlexBomber12/megaraid-dashboard. В отдельном каталоге repo выполнен git clone с GitHub. git status -sb показал только main...origin/main, git rev-parse HEAD дал **059d2f3e510553ac0e59e58f414749b9d41fca91**, 12.12.2026, родитель 2bce56358bbf586225e5761145dc2785ed079aa9. Локальных изменений в новой копии не было. Старые каталоги не правились. git log -12 --oneline, git ls-files (526 путей), git grep, чтение текстов и AST Python использованы для обхода проекта. Текущие договорённости проверялись по коду, а не по историческим tasks. Вложенных AGENTS нет. Отдельных ADR не обнаружено. Контрольные точки #155, #161–170 важны для BBU, firmware, миграций и доставки. Запрос GitHub workflow runs для SHA вернул пустой список. Это не доказывает отсутствия проверок.

Исходный снимок для исполнения получен git archive HEAD, до правок. Хост Windows 11 build 26300, CPython 3.12.16, SQLite 3.53.1, pytest 8.4.2, pytest-asyncio 1.5, pytest-cov 7.1, FastAPI 0.168.3, Starlette 1.10, SQLAlchemy 2.1.10, Alembic 1.20.1, Pydantic 2.14.4, APScheduler 3.11.3, structlog 25.5, Rich 15, Playwright 1.66.0. Отдельный venv создан uv, установлен .[dev]. WSL не установлен, Docker в PATH нет. Linux, ядро, systemd, nginx и защищённые пути SERVER не эмулировались. Python в CI 3.12, deploy/runtime-lock.txt фиксирует другие версии, в том числе SQLAlchemy 2.0.49 и FastAPI 0.136.1.

Перед опытами проверены скрипты, маршруты запуска, conftest и fake. Только экспорт исходников без .env, локальные фиктивные учётные данные, новое дерево временных каталогов, SQLite memory или файлы внутри рабочей области. Внешний загрузчик очищал окружение, ограничивал socket connect/bind и DNS петлевым интерфейсом, sqlite3.connect рабочим деревом и запуск процессов списком локальных инструментов и временными файлами. Добавлен запрет Python-записей вне дерева. Первые попытки блокировали даже NUL и не учитывали пустой executable в событии Popen Windows. Для следующих прогонов явно назначался файл pytest-лога и учитывалась командная строка. HTTPS использовал локальный сертификат OpenSSL, тестовый uvicorn, временные порты и профиль браузера. Fake и контекст authenticated_page дополнительно проверяют адреса. Оповещения проверялись через FakeSender, HTTPX MockTransport и двойники SMTP. Сеть для получения проекта, документации и пакетов отделена от опытов. Это ограничения процесса и выбранных границ, не изолирующая ОС. Дочерние процессы не наследуют Python audit hook. Для повторения использовать отдельную Linux-среду без устройств, реальных секретов, внешней сети, сокетов и подключённых каталогов production. Не переносить Windows-подстановки в приложение.

## Команды и первичный результат

Команды ниже дают последовательность для чистого Linux-стенда. Установка зависимостей выполняется при подготовке. Локально pytest вызывался через pytest.main из изолирующего загрузчика. Варианты и неудачи разделены ниже. Проверки CI не изменялись.

~~~sh
git rev-parse HEAD
git status -sb
git archive --format=zip -o ../base.zip HEAD
uv venv --python 3.12 ../env
uv pip install --python ../env/bin/python -e '.[dev]'
. ../env/bin/activate
ruff check .
ruff format --check .
mypy src scripts/deploy_release.py scripts/locate_activity.py
for file in scripts/*.sh; do bash -n "$file"; done
python -m build --no-isolation --wheel
python -m pytest
python -m pytest -o addopts= tests/integration --no-cov
python -m pytest -o addopts= tests/e2e --browser chromium --no-cov
~~~

| Опыт | Результат и значение |
|---|---|
| U · native | По умолчанию собрано 1766, 515 deselected, 1 skipped, 105 ошибок сбора (102 fcntl, 3 pwd), 18,06 с. До исполнения тестов не дошло. Integration (515 собрано) и E2E с -x остановились на fcntl. Покрытие не подтверждено |
| U1 · разведочный запуск | Внешний адаптер msvcrt вместо flock, getuid=0 как фиктивный идентификатор. -o addopts= -m 'not integration' --continue-on-collection-errors, исключены e2e, integration, test_scripts и test_locate_activity.py. 2374 passed, 706 failed, 142 errors, 70 skipped за 528,72 с. 767 сообщений об отсутствии O_NOFOLLOW, 45 TypeError в первой версии перехвата Popen. Числа не измеряют дефектность приложения |
| F · уточнение | В отдельных процессах Python -X utf8, адаптер для shebang только двух имён под временным корнем, O_NOFOLLOW=0 только для совместимости. pytest -q -o addopts= tests/test_services tests/test_storcli tests/test_db tests/test_alerts tests/test_config.py tests/test_action_capabilities.py tests/test_web/test_healthz.py tests/test_web/test_auth.py tests/test_web/test_csrf.py tests/test_web/test_metrics_controller.py tests/test_web/test_metrics_drives.py tests/test_web/test_main_page_refresh.py tests/test_versioning.py. 2275 passed, 48 failed за 155,59 с. Из них 16 формат дат %-d, 21 O_NONBLOCK, 3 пути, 3 права создания ссылок, по одному tzset, mkfifo, PermissionError, executable bit и расхождение времени на 1 мкс. Повтор теста времени прошёл. Подменённые флаги не доказывают защиту файлов |
| F2 · web | В tests/test_web проверены drive_actions_routes, routes_locate_branches, main_page, drive_grid_partial, controller_detail_page, drive_replace_routes, events_routes и отдельно узел scheduler:90. 161 passed, 1 failed, overview.py:518 из-за %-d. Второй набор test_full_rollout, test_operator_chain_audit, actions_panel, maintenance_routes, routes, rate_limit, security_headers, operator_control_inventory дал 257 passed, 1 failed. В inventory.py ключи str(Path) с обратным слешем. Сопоставление всех 25 ключей с прямым слешем совпало, тест оставлен как есть |
| I · локальный HTTPS | После устранения WinError 193 для shebang без изменения файлов тестов запущены все 515. За 462,48 с 511 passed, 4 failed. test_mutation_result_matrix[audit-foreign-import/clear] два ReadTimeout, test_maintenance_audit_failure_rolls_back_state[/maintenance/stop] незавершённое тело, test_foreign_import_with_no_local_vd_uses_live_safety_evidence[none] 502 вместо 200. Повтор только этих четырёх с прежними ограничениями дал 4 passed за 11,71 с. Причина не установлена. Нагрузка и 0,5 с на fake возможны, это не зелёный полный прогон |
| B · браузер | После ошибки запуска Edge использован --browser-channel chrome в Chromium Playwright, -o addopts= tests/e2e -q. 322 passed за 493,24 с. HTTPS, новые БД и контексты, общий сервер, Collector выключен, данные заданы тестами. Новое наблюдение не приходит с оборудования |
| L · сборка | Ruff check прошёл, format --check 330 файлов исходного дерева, bash -n всех шести скриптов Git Bash прошёл. Нативный mypy дал 42 ошибки в 5 файлах, с --platform linux те же цели прошли (64 файла). Это проверка типов. Wheel 0.1.0 собран. ShellCheck и настоящая установка не проверены |

Не складывать пересекающиеся запуски. Предупреждение Starlette о переходе TestClient с httpx присутствовало, ошибкой запроса его не считали. Все диагностические прогоны без стандартных addopts являются дополнением к U. Ни один не заменяет обязательный gate.

## R · воспроизводимый опрос

В корне проверяемой версии с установленными dev-зависимостями выполнить **python -X utf8 docs/audit-2026-12/replay.py**. При экспорте исходного SHA скопировать только этот диагностический файл из рабочей копии. Скрипт не запускает scheduler, HTTP или оповещения. Он применяет Alembic к новому файлу и вызывает CollectorService.run_once. Вместо устройства граница запускает Python -I -S, который копирует ответ на stdout. JSON проходит настоящий runner, парсеры, детектор и commit. Входы tests/fixtures/storcli/redacted не считаются подписанными снимками. c0 содержит версию 007.3703 в наборе инвентаризации, 123_* реконструируют отдельные поля версий по STORCLI_123_COMPATIBILITY. Для R температуры PD синтетически установлены в 35°C. Дополнительные patrol/cc не подтверждены. «Healthy» ниже относится только к диску 252:0. У контроллера уже есть температурное событие.

Выход CASE содержит сценарий, результат опроса, последний id, совпадение исходного SN, флаг SMART, оценку диска, общее число событий и последнюю категорию. Это диагностический вывод. Нулевой код завершения не оценивает безопасность.

~~~text
normal  True     1 True  False Healthy  2 controller_temperature
yes     True     2 True  True  Critical 3 smart_alert
yes     True     3 True  True  Critical 3 smart_alert
unknown True     4 True  False Healthy  3 smart_alert
swap    True     5 False False Healthy  5 pd_state
key     KeyError 5 False False Healthy  5 pd_state
count   False    5 False False Healthy  6 system
numeric False    5 False False Healthy  7 system
empty   False    5 False False Healthy  8 system
broken  False    5 False False Healthy  9 system
root    False    5 False False Healthy 10 system
failure False    5 False False Healthy 11 system
recover True     6 True  False Healthy 14 system
~~~

При отказе видна предыдущая строка БД. Из этого одного нельзя заключать, что UI скрывает сбой. key не добавил предупреждения. В dev-выводе collection_failed Rich раскрыл локальные Settings с маркерами alert_smtp_password и admin_password_hash, SN и содержимое ответа. В первом запуске вывод traceback в cp1252 сам вызвал UnicodeEncodeError. Для повторов использован UTF-8. Полные трассы исключены из репозитория.

## D, H, B2, P, L · независимые контрпримеры и контроль

1. **D**. Alembic upgrade 0009_event_deliveries, вставка события 42 от 2026-01-01 01:02:03 с telegram/retry/2. sqlite3.Connection.backup в отдельный файл. На исходной копии триггер BEFORE UPDATE ON alembic_version с SELECT RAISE(ABORT,'interrupted'). Запустить upgrade head, удалить только тестовый триггер, повторить. IntegrityError, остались outcome и версия 0009, затем duplicate column name: outcome. H повторил на отдельной 0009 через get_engine, engine.begin и app._upgrade_database(connection=...), результат тот же. Это контролируемый отказ изменения версии, не эксперимент с потерей питания.
2. **D**. Восстановление backup в третий файл, два upgrade head. integrity_check ok, foreign_key_check пуст, 23 индекса вместе с автоматическими, join дал (42, исходное время, NULL, 42, telegram, retry, 2). Недопустимый outcome отвергнут. BEGIN IMMEDIATE в соседнем соединении, busy timeout опыта 60 мс вместо 5000, insert_snapshot дал database is locked. После rollback обоих соединений вставка прошла, 3 родительских строки вместо 2. Подмена версии на unknown в копии вызвала database_migration_failed.
3. **D**. Через test_scheduler._service, Settings с raw=2, hourly=1 и два _healthy снимка 01:00 и 11:00 UTC 1 января, температуры одного SN 70 и 30. Вызвать _run_retention_transaction в 03:30 3 и 4 января. Каждый раз результат (8,8,1,8). SELECT sample_count,temperature_celsius_max FROM pd_metrics_daily WHERE slot_id=0 дал (1,70), затем (1,30) вместо (2,70). Повтор за 4 января (0,0,0,0), максимум не вернулся.
4. **H**. Локальный TestClient с HTTPS base_url, Basic и CSRF. Без фоновых задач /healthz дал 200, ok/ok/idle. Включить отображение статуса сбора в app.state.settings как в test_observation_health. Сохранить _fault(_healthy(...), 'vd-degraded') с текущим временем, затем здоровый снимок на сутки вперёд. GET / до и после вернул 200, controller-state сменился с Critical на Healthy, data-observation-warning отсутствует. Отдельно D подтвердил observation_warning=None. Пересоздание app на той же БД дало 200.
5. **H**. В режиме locate с выключенным read-only и неактивным maintenance выполнить POST /drives/252:0/locate/stop только с перехватом create_subprocess_exec. Дочерний Python печатает JSON с одним Command Status. Два варианта — Controller=1, Status=Success и Controller=0, Status=Success, Detailed Status=[{Status:Failure}]. В обоих 200, command_accepted=true, led_state=unverified, две записи «locate stop drive 252:0 succeeded». Никакой команды внешнему CLI не передавалось.
6. **B2**. В disposable E2E с authenticated_page, snapshot_with_drives и fake_storcli открыть /, обновить VirtualDriveSnapshot.state до Dgrd в отдельной транзакции. Дважды использовать page.route для URL / с times=1, text/html и пустым body документа, сначала 503, затем 200. После каждого ответа и ещё раз без перехвата ждать page.evaluate('window.liveRefresh.refresh()'). Пары [data-live-status].dataset.state и .controller-state.innerText последовательно live Healthy, stale Healthy, live Healthy, live Critical. Fake вызовов не получил.
7. **P**. run_storcli для show с дочерним процессом Python. Завершение с 9 и сон 3 с при timeout_seconds=0.4 дали StorcliCommandFailed, после timeout процесс завершён. В отдельном опыте отменить задачу через 80 мс после запуска двухсекундного sleeper. Через 200 мс returncode=None, позднее естественный выход 0. Процесс дождались. Повторный захват collector lock вернул None, после освобождения 50 циклов захвата не изменили число handles (264 → 264, только адаптер Windows).
8. **L**. git archive --format=tar HEAD и wheel из изолированного дерева, полный runtime-lock, **только** wheel приложения, синтетические разные SHA. Временный каталог без ссылок, O_NONBLOCK и O_NOFOLLOW заменены нулём только в этом процессе Windows. deploy_release.make_bundle и main(['plan', ...]) дали plan_verified и offline_install=true. Хеши четырёх файлов до и после совпали. Изменённый lock отвергнут с кодом 1. Контракт plan обещает проверку хешей, но не гарантирует установку. Отдельно pip download --only-binary=:all: --implementation cp --python-version 312 --abi cp312 --no-deps с платформами manylinux2014, 2_28, 2_34 x86_64 получил 43 wheel. pip install --dry-run выбрал Windows marker colorama. uv pip install --offline --no-index --find-links offline --python-platform x86_64-manylinux_2_34 --dry-run --reinstall -r deploy/runtime-lock.txt с wheel приложения и Python 3.12 разрешил 44 пакета. Установку на Linux это не подтверждает.

## M · точечные мутации

Для каждой пары распаковывался git archive 059d2f3 в новый каталог. PYTHONPATH начинался с его src. В отдельных процессах запускались одинаковые python -B -m pytest -q -o addopts= --tb=line по указанным файлам через адаптер F. Затем восстанавливался исходный файл и удалялась только созданная копия. Тесты не редактировались. В таблице приведены число успешных контролей и число упавших проверок после изменения. Набор ограничен профильными файлами. Выживание относится только к ним.

| ID | Изменение под src/megaraid_dashboard | Проверки под tests/ | Контроль → падения |
|---|---|---|---|
| M0 | services/drive_health.py, не учитывать predictive_failures | test_services/test_drive_health | 35 → 3, в том числе optimal вместо critical |
| M1 | services/scheduler.py:108, убрать запись ошибки сбора | test_scheduler::test_run_once_records_failure_and_recovery | 1 → 1, событий 0 вместо 2 |
| M2 | services/event_detector.py:453, убрать условие предыдущего SMART=False | test_event_detector, test_critical_user_scenarios, затем также test_alert_detection_delivery, test_event_detector_branches, _roc, _foreign_config | 143 → 0, расширено до 216 → 0. Повтор R показал 4 события вместо 3 на втором Yes |
| M3a | storcli/parser.py:616, удалить сравнение числа PD с длиной списка | test_collector, test_alert_detection_delivery, test_storcli/test_parser | 88 → 0, исключено из оценки. Строка 640 сравнивает число уникальных слотов с тем же итогом. R numeric всё ещё отклонён. Полная эквивалентность для дубликатов не установлена |
| M3b | Там же после чтения pd_count при type(pd_count) is int заменять его на len(physical_drives) | те же три файла | 88 → 0. R numeric с итогом 9 и восемью согласованными строками стал True, id 6 вместо сохранённого 5 |
| M4 | services/observation_health.py, вместо captured < now − window проверять captured > now + window | test_observation_health | 11 → 2, пропала stale-индикация |
| M5 | services/scheduler.py, первый commit заменён rollback | test_scheduler::test_run_once_persists_snapshot_and_events | 1 → 1, один снимок вместо двух |
| M6 | services/firmware_alerts.py, исключить проверку n not in partial | test_firmware_alerts | 9 → 1, две записи вместо одной |
| M7 | services/action_capabilities.py:9, игнорировать read-only | test_action_capabilities::test_disabled_reason | 16 → 8, среди них разрешение вместо отказа. Часть падений отражает только текст |
| M8 | storcli/models.py:129, добавить no к истинным значениям | test_storcli/test_models, test_storcli/test_parser, test_collector | 215 → 2, модель и разбор реального формата |
| M9 | services/observation_health.py, удалить фильтр captured_at <= now | test_observation_health | 11 → 1, принят единственный будущий снимок. Исходная реализация всё равно пропускает смесь дат H |
| M10 | storcli/parser.py:643, отключить проверку пустого SN | файлы M3a | 88 → 1, test_alert_detection_delivery:419 |

Итого девять обнаруженных изменений и два доказанных пропуска. M3a не включён. Первоначальные запуски test_scheduler для M1 и M5 имели по одному сбою контроля времени, поэтому для сравнения повторены чистые пары с конкретными наблюдаемыми исходами. Нет оснований вычислять процент надёжности по этой выборке.
