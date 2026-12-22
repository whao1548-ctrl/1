# 数据备份

`workout.sqlite3` 是首次云端备份时通过 SQLite backup API 生成的一致性快照。
恢复时，先停止应用，再将它复制到项目的 `data/workout.sqlite3`。
该快照不会随日常数据库写入自动更新。
