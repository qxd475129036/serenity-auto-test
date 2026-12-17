-- rsl 库建表脚本：SQLite 语法。启动时不自动执行（D-005），仅作 DDL 参考与测试夹具，必须幂等。
CREATE TABLE IF NOT EXISTS rsl_note (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
