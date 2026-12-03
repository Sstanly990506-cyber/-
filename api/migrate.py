"""Apply the PostgreSQL schema before starting application instances."""

from api import storage
from api.records import migrate_record_schema


def main():
    if not storage.DATABASE_URL:
        raise SystemExit('請設定 DATABASE_URL 後再執行資料庫遷移。')
    storage.ensure_storage()
    migrate_record_schema()
    print('資料庫遷移已完成。')


if __name__ == '__main__':
    main()
