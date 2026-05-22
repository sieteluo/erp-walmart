import sys
import sqlite3
from config.settings import DB_PATH


def fetch_rows(cur):
    columns = [col[0] for col in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def print_rows(rows):
    if not rows:
        print("没有查询到数据")
        return

    for row in rows:
        print(
            f"ID: {row.get('id')} | "
            f"批次ID: {row.get('batch_id')} | "
            f"店铺: {row.get('store_code')} / {row.get('store_name')} | "
            f"类型: {row.get('import_type')} | "
            f"文件: {row.get('file_name')} | "
            f"新增订单: {row.get('inserted_orders')} | "
            f"更新订单: {row.get('updated_orders')} | "
            f"新增明细: {row.get('inserted_items')} | "
            f"跳过明细: {row.get('skipped_items')} | "
            f"状态: {row.get('status')} | "
            f"时间: {row.get('created_at')}"
        )
        if row.get("error_message"):
            print(f"  错误信息: {row['error_message']}")
        print("-" * 140)


def query_recent_logs(conn, limit=50):
    print(f"\n=== 最近 {limit} 条导入日志 ===\n")
    cur = conn.cursor()
    cur.execute(
        """
        SELECT *
        FROM import_log
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    )
    rows = fetch_rows(cur)
    print_rows(rows)


def query_by_batch_id(conn, batch_id):
    print(f"\n=== 批次 {batch_id} 的导入日志 ===\n")
    cur = conn.cursor()
    cur.execute(
        """
        SELECT *
        FROM import_log
        WHERE batch_id = ?
        ORDER BY id DESC
        """,
        (batch_id,),
    )
    rows = fetch_rows(cur)
    print_rows(rows)
    return rows


def query_by_store_code(conn, store_code, limit=50):
    print(f"\n=== 店铺 {store_code} 的最近 {limit} 条导入日志 ===\n")
    cur = conn.cursor()
    cur.execute(
        """
        SELECT *
        FROM import_log
        WHERE store_code = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (store_code, limit),
    )
    rows = fetch_rows(cur)
    print_rows(rows)


def get_batch_data_count(conn, batch_id):
    cur = conn.cursor()

    cur.execute(
        "SELECT COUNT(*) FROM orders WHERE batch_id = ?",
        (batch_id,),
    )
    order_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM order_items WHERE batch_id = ?",
        (batch_id,),
    )
    item_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM import_log WHERE batch_id = ?",
        (batch_id,),
    )
    log_count = cur.fetchone()[0]

    return order_count, item_count, log_count


def delete_by_batch_id(conn, batch_id, delete_log=True):
    rows = query_by_batch_id(conn, batch_id)
    if not rows:
        print("未找到该批次日志，取消删除")
        return

    order_count, item_count, log_count = get_batch_data_count(conn, batch_id)

    print("\n=== 将要删除的数据 ===")
    print(f"批次ID: {batch_id}")
    print(f"orders 数量: {order_count}")
    print(f"order_items 数量: {item_count}")
    print(f"import_log 数量: {log_count}")
    print("\n注意：此操作不可恢复。")
    confirm = input("确认删除请输入 y，取消请输入其他任意内容: ").strip().lower()

    if confirm != "y":
        print("已取消删除")
        return

    cur = conn.cursor()
    try:
        # 先删明细
        cur.execute(
            "DELETE FROM order_items WHERE batch_id = ?",
            (batch_id,),
        )
        deleted_items = cur.rowcount

        # 再删订单
        cur.execute(
            "DELETE FROM orders WHERE batch_id = ?",
            (batch_id,),
        )
        deleted_orders = cur.rowcount

        deleted_logs = 0
        if delete_log:
            cur.execute(
                "DELETE FROM import_log WHERE batch_id = ?",
                (batch_id,),
            )
            deleted_logs = cur.rowcount

        conn.commit()

        print("\n删除完成：")
        print(f"已删除 order_items: {deleted_items}")
        print(f"已删除 orders: {deleted_orders}")
        if delete_log:
            print(f"已删除 import_log: {deleted_logs}")

    except Exception as e:
        conn.rollback()
        print(f"删除失败: {e}")
        raise


def print_usage():
    print("用法：")
    print("1. 查看最近 50 条导入日志")
    print("   python manage_import_log.py")
    print("")
    print("2. 查看指定批次日志")
    print("   python manage_import_log.py batch 20260403_182530")
    print("")
    print("3. 查看指定店铺最近导入日志")
    print("   python manage_import_log.py store WM_US_001")
    print("")
    print("4. 查看最近 N 条导入日志")
    print("   python manage_import_log.py recent 20")
    print("")
    print("5. 删除指定批次（会先查询再确认）")
    print("   python manage_import_log.py delete 20260403_182530")
    print("")
    print("6. 删除指定批次，但保留 import_log")
    print("   python manage_import_log.py delete_keep_log 20260403_182530")


def main():
    conn = sqlite3.connect(DB_PATH)

    try:
        args = sys.argv

        if len(args) == 1:
            query_recent_logs(conn, limit=50)
            return

        if len(args) == 3:
            mode = args[1].strip().lower()
            value = args[2].strip()

            if mode == "batch":
                query_by_batch_id(conn, value)
                return

            if mode == "store":
                query_by_store_code(conn, value, limit=50)
                return

            if mode == "recent":
                try:
                    limit = int(value)
                except ValueError:
                    print("recent 参数必须是数字")
                    return
                query_recent_logs(conn, limit=limit)
                return

            if mode == "delete":
                delete_by_batch_id(conn, value, delete_log=True)
                return

            if mode == "delete_keep_log":
                delete_by_batch_id(conn, value, delete_log=False)
                return

        print_usage()

    finally:
        conn.close()


if __name__ == "__main__":
    main()