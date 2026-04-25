import sqlite3, pandas as pd
conn = sqlite3.connect("data/qa_audit_log.db")
pd.read_sql_query("SELECT * FROM qa_logs", conn).to_excel("审计报告.xlsx", index=False)