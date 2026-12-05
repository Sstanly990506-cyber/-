"""Format customer-visible LINE work-order lists and individual status replies."""
import re


def _build_customer_help_text(customer_name):
    return (
        f'【{customer_name}查詢窗口】\n'
        '請按下方按鈕，或 @三青 後輸入：\n'
        '- 未完成工單\n'
        '- 已完成工單／已送出工單\n'
        '- 工單 115070051\n'
        '- 上次那個玉米的工單好了嗎？\n'
        '此窗口只顯示貴公司的工單編號、品名與狀態。'
    )


class CustomerOrderReply(str):
    def __new__(cls, text, order_numbers=(), status='未完成', page=1, pages=1, order_ids=(), item_keyword=''):
        result = super().__new__(cls, text)
        result.order_numbers, result.status, result.page, result.pages = tuple(order_numbers), status, page, pages
        result.order_ids = tuple(order_ids)
        result.item_keyword = item_keyword
        return result


def _format_customer_order_status(row, include_item=False):
    number = row.get('orderNumber') or '-'
    item = re.sub(r'\s+', ' ', str(row.get('itemName') or '')).strip()[:100]
    title = f'{number}（{item}）' if item and include_item else number
    return f'您好，工單 {title} 目前狀態是「{row.get("status") or "尚未填寫"}」。'


def _customer_order_choices(shown, header, status='未完成', page=1, pages=1, more=False, item_keyword=''):
    lines = [header]
    lines.extend(f'{index}. {_format_customer_order(row)}' for index, row in enumerate(shown, 1))
    if more:
        lines.append('可按下一頁，或輸入更完整的品名縮小範圍。' if item_keyword
                     else '先顯示最新 8 張，可輸入更完整的品名縮小範圍。')
    lines.append('可點工單編號，或引用這則訊息回「第二張」。')
    return CustomerOrderReply('\n'.join(lines), (row['orderNumber'] for row in shown if row.get('orderNumber')),
                              status, page, pages, (row.get('id') for row in shown), item_keyword)


def _format_customer_order(row):
    number = row.get('orderNumber') or '-'
    item = re.sub(r'\s+', ' ', str(row.get('itemName') or '品名未填')).strip()[:100]
    status = row.get('status') or '尚未填寫'
    return f'{number} / {item} / {status}'
