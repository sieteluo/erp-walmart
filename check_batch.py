import sys
import sqlite3
from config.settings import DB_PATH


def query_all_batches(conn):
    print("\n=== 所有批次统计 ===\n")

    sql = """
    SELECT
        batch_id,
        COUNT(DISTINCT platform_order_id) AS order_count,
        COUNT(*) AS item_count,
        MIN(created_at) AS first_time,
        MAX(created_at) AS last_time
    FROM orders
    WHERE batch_id IS NOT NULL
    GROUP BY batch_id
    ORDER BY batch_id DESC
    """

    cur = conn.cursor()
    cur.execute(sql)

    rows = cur.fetchall()

    if not rows:
        print("没有找到任何批次数据")
        return

    for r in rows:
        print(
            f"批次ID: {r[0]} | 订单数: {r[1]} | 明细数: {r[2]} | 时间范围: {r[3]} ~ {r[4]}"
        )


def query_batch_detail(conn, batch_id):
    print(f"\n=== 批次详情：{batch_id} ===\n")

    cur = conn.cursor()

    # 订单数量
    cur.execute(
        "SELECT COUNT(*) FROM orders WHERE batch_id = ?",
        (batch_id,)
    )
    order_count = cur.fetchone()[0]

    # 明细数量
    cur.execute(
        "SELECT COUNT(*) FROM order_items WHERE batch_id = ?",
        (batch_id,)
    )
    item_count = cur.fetchone()[0]

    print(f"订单数: {order_count}")
    print(f"明细数: {item_count}")

    # 示例订单
    print("\n--- 示例订单（前10条） ---")

    cur.execute(
        """
        SELECT store_code, platform_order_id, payment_time
        FROM orders
        WHERE batch_id = ?
        ORDER BY payment_time DESC
        LIMIT 10
        """,
        (batch_id,)
    )

    rows = cur.fetchall()
    for r in rows:
        print(f"店铺: {r[0]} | 平台单号: {r[1]} | 时间: {r[2]}")


def query_store_batches(conn, store_code):
    print(f"\n=== 店铺 {store_code} 的批次 ===\n")

    sql = """
    SELECT
        batch_id,
        COUNT(*) AS order_count
    FROM orders
    WHERE store_code = ?
      AND batch_id IS NOT NULL
    GROUP BY batch_id
    ORDER BY batch_id DESC
    """

    cur = conn.cursor()
    cur.execute(sql, (store_code,))
    rows = cur.fetchall()

    if not rows:
        print("该店铺没有批次数据")
        return

    for r in rows:
        print(f"批次ID: {r[0]} | 订单数: {r[1]}")


def main():
    conn = sqlite3.connect(DB_PATH)

    try:
        args = sys.argv

        if len(args) == 1:
            # 无参数 → 查全部批次
            query_all_batches(conn)

        elif len(args) == 2:
            arg = args[1]

            # 判断是 batch_id 还是 store_code
            if arg.isdigit() or "_" in arg:
                query_batch_detail(conn, arg)
            else:
                query_store_batches(conn, arg)

        else:
            print("用法：")
            print("1. 查看所有批次：")
            print("   python check_batch.py")
            print("")
            print("2. 查看某个批次详情：")
            print("   python check_batch.py 20260403_182530")
            print("")
            print("3. 查看某店铺批次：")
            print("   python check_batch.py US01")

    finally:
        conn.close()


if __name__ == "__main__":
    main()