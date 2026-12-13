# Находки ИИ и решения

Issue [#37](https://github.com/AIProgramIngeneering2026/team-vlm/issues/37)

Промпт и перечень переданного контекста: [p5-ai-prompt.md](p5-ai-prompt.md).
Ниже — пробелы тестирования, а не подтверждённые дефекты production. Все новые проверки проходят без изменения production-кода.

| Находка | Решение | Проверка в tests/test_p5_integration.py |
|---|---|---|
| Проверки отказа Tool в памяти не доказывают сохранение failed в SQLite | Добавлены ожидаемый ToolExecutionError и неожиданный RuntimeError; новый repository читает failed, без результата и секретов в ошибке | test_durable_tool_failure_expected_and_unexpected_persists_failed |
| Ключ проверялся спустя 25 часов, но не ровно через 24 часа | Добавлен тест: за микросекунду до TTL повтор, ровно на TTL новое создание | test_key_ttl_exact_expiry_allows_new_job |
| Rollback обновления состояния не доказывает атомарность первоначального Job+ключа | Добавлен настоящий SQLite trigger, прерывающий INSERT ключа; Job, history и ключ отсутствуют, повтор после снятия отказа успешен | test_create_once_key_insert_failure_rolls_back_job_and_history |
| Успешная миграция не проверяет откат DDL при ошибке следующего statement | Добавлен временный SQL с ошибкой; после rollback нет таблиц и версии, нормальная миграция затем успешна | test_migration_invalid_sql_rolls_back_schema_and_version |
| Unit cancel во время fake Tool не доказывает сохранение отмены DurableDispatcher | Event управляет Tool, отмена идёт через HTTP, новый repository читает cancelled без результата | test_durable_cancel_during_tool_persists_cancelled_without_result |
| Гонка cancel/finish в зазоре перед сохранением результата | Добавлено точное чередование: после последней проверки отмены, перед транзакцией finish сохраняем cancel; реальная SQLite не должна публиковать result или done в истории | test_durable_cancel_before_finish_commit_preserves_cancelled |
| Разделение ключей по владельцу не проверялось совместно с истечением TTL | Два владельца используют одинаковый ключ; на точной границе TTL второй получает новую свою задачу, но не доступ к первой | test_key_expiry_other_owner_same_key_cannot_replay_foreign_job |
| Отказ внешнего геокодера | Неприменим к текущему frame/filter: они не вызывают Geocoder; при реализации соответствующего Tool нужен отдельный тест | нет |
