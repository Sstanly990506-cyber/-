"""Parse LINE mentions, work-order codes, item terms, and menu selections."""
import re
import unicodedata
from dataclasses import dataclass

BOT_MENTION_ALIASES = ('三青實業有限公司', '三青系統', '三青', 'sanqing')


@dataclass(frozen=True)
class CustomerOrderQuery:
    action: str
    term: str = ''
    status: str = ''
    page: int = 1


def parse_customer_order_query(text, customer):
    normalized = _normalize_command(_strip_bot_prefix(text))
    explicit_item = re.fullmatch(r'(?:品名|產品名稱)[：:\s]*([0-9]+)', normalized)
    if explicit_item:
        return CustomerOrderQuery('numeric_item', explicit_item[1])
    if not _has_any(normalized, ('品名', '產品名稱')):
        number = _extract_customer_order_keyword(text)
        if number:
            return CustomerOrderQuery('ambiguous_number' if re.fullmatch(r'[0-9]+', normalized) else 'order', number)
    if _choice_number(text) is not None and not _item_key(text).isdigit():
        return CustomerOrderQuery('quoted_choice')
    status = _extract_order_status(normalized)
    page_match = re.search(r'第(\d+)頁', normalized)
    if page_match or _is_customer_list_request(normalized):
        page = int(page_match.group(1).lstrip('0')[:10] or '1') if page_match else 1
        return CustomerOrderQuery('list', status=status, page=page)
    return CustomerOrderQuery('interpret', _extract_item_keyword(text, customer), status)

# Keep only item terms from familiar ways of asking about an order. An
# ambiguous term falls back to the existing customer list without opening a task.
_ITEM_REQUEST = re.compile(
    r'^(?:請問|可不可以|可以|麻煩|幫我|查詢|查一下|查|一下|品名|產品名稱'
    r'|想知道|我想問|我想查|我的|我們的|上一次|上次|上回|之前|這次|這個|那個|這張|那張|那一張|那一筆|那一批|這批|那批|看一下|幫忙|請幫忙|的)+'
)
_ITEM_SUFFIX = re.compile(
    r'(?:的|的那張|這張|那張|那一張|那一筆|那一批|這批|那批|這個|那個|工單|訂單|現在|目前|已經|已完成|未完成|已送出|已出貨|'
    r'好了嗎|好了吗|好了沒|做好了沒|做好了嗎|做完了嗎|完工了嗎|完成了嗎|弄完了嗎|出貨了嗎|送出了嗎|'
    r'(?:預計)?(?:什麼時候|甚麼時候|幾點|何時)(?:會|可以|能)?(?:好|完成|完工|交貨|出貨)|'
    r'進度(?:如何|怎樣|怎麼樣)?|狀態(?:如何|怎樣|怎麼樣)?|做到哪裡了?|做到哪了?|處理到哪裡了?|進行到哪裡了?|處理到哪了?|進行到哪了?|到哪了|怎麼樣了|怎樣了|'
    r'能出貨嗎|可以送了嗎|了嗎|呢|嗎)+$'
)


def _is_customer_list_request(normalized):
    return normalized in {
        '工單排程', '排程', '我的工單', '工單進度', '查工單', '工單', '訂單',
        '已完成工單', '已送出工單', '未完成工單', '我的工單好了嗎？',
    } or bool(re.fullmatch(
        r'(?:請問|幫我查|列出)?(?:我的|我們的)?(?:未完成|尚未完成|還沒完成|已完成|已送出|還沒送出|未送出|尚未出貨|未出貨)'
        r'的?(?:工單|訂單)(?:有哪些|有哪幾張|還有幾張)?[?？。！!]*', normalized,
    ))


def _extract_customer_order_keyword(text):
    value = _strip_bot_prefix(text)
    # Ignore dates. Only accept a code on its own or next to a work-order label.
    value = re.sub(r'(?<!\d)\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}日?(?!\d)', ' ', value)
    token = r'(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*'
    standalone = re.fullmatch(token, value.strip(' ：:#，,。?？'))
    if standalone and len(standalone[0]) >= 3:
        return standalone[0]
    # A code after a label must end before a separator, or a recognized inquiry suffix.
    labeled = re.finditer(r'(?:工單|訂單)(?:單號|編號)?|(?:單號|編號)', value)
    for label in labeled:
        match = re.match(rf'\s*[:：#]?\s*({token})(?=$|[\s,，。?？：:]|目前|現在|進度|狀態|好了|完成了)', value[label.end():])
        if match and len(match[1]) >= 3:
            return match[1]
    match = re.search(rf'(?<![A-Za-z0-9_-])({token})\s*(?:工單|訂單|(?:現在|目前)?(?:的)?(?:進度|狀態|好了嗎|做完了嗎|(?:預計)?(?:什麼時候|何時|幾時)(?:會|可以|能)?(?:好|完成|完工)))', value)
    return match[1] if match and len(match[1]) >= 3 else ''


def _item_key(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text or '')).casefold())


def _extract_item_keyword(text, customer):
    value = _item_key(_strip_bot_prefix(text))
    for part in re.split(r'[?？!！。；;]', value):
        part = re.sub(r'(?<!\d)\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?!\d)', '', part)
        part = re.sub(r'[，,：:「」『』“”]', '', part)
        if _item_key(customer) and part.startswith(_item_key(customer)):
            part = part[len(_item_key(customer)):]
        part = _ITEM_SUFFIX.sub('', _ITEM_REQUEST.sub('', part))
        if part in {'今天', '今日', '昨天', '明天', '交貨', '有哪幾張', '有哪些', '還有什麼', '到哪了', '排程', '未結'}:
            continue
        if 2 <= len(part) <= 80 and not part.isdecimal() and not re.search(r'第\d+頁', part):
            return part
    return ''


def _choice_number(text):
    text = _item_key(text).strip('。!？?，,')
    match = re.fullmatch(r'(?:我想查|我要查|選(?:擇)?|我要|幫我查|請查|查)?(?:第([0-9]{1,2}|[一二兩三四五六七八九十])(?:張工單|筆工單|個工單|張|筆|個)?|([0-9]{1,2}))(?:[，,]?謝謝)?', text)
    if not match:
        return None
    value = match[1] or match[2]
    return int(value) if value.isdecimal() else dict(zip('一二兩三四五六七八九十', (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))[value]


def _normalize_command(text):
    return re.sub(r'\s+', '', str(text or '').strip()).lower()


def _has_any(normalized, words):
    return any(word in normalized for word in words)


def _is_pending_order_question(normalized):
    return _has_any(normalized, (
        '未完成工單', '待處理工單', '未結工單', '還沒好', '沒做完',
        '待辦工單', '今天要做什麼', '今天做什麼', '要做什麼', '待辦',
    ))


def _extract_order_status(normalized):
    if _has_any(normalized, ('未送出', '尚未出貨', '還沒送出', '未出貨')):
        return '未送出'
    if _has_any(normalized, ('已送出', '已出貨', '送出了', '送過去')):
        return '已送出'
    if _has_any(normalized, ('未完成', '還沒完成', '尚未完成', '還沒做完', '尚未做完', '沒做完')):
        return '未完成'
    if _has_any(normalized, ('已完成', '完成的', '做完的')):
        return '已完成'
    if _is_pending_order_question(normalized):
        return '未完成'
    return ''


def _strip_bot_prefix(text):
    value = str(text or '').strip()
    value = _remove_invisible_chars(value)
    value = re.sub(rf'^@?\s*({_bot_alias_pattern()})\s*[,，:：]?\s*', '', value, flags=re.IGNORECASE)
    return value.strip()


def _strip_bot_mention(text):
    value = str(text or '').strip()
    value = _remove_invisible_chars(value)
    return re.sub(rf'^@\s*({_bot_alias_pattern()})\s*[,，:：]?\s*', '', value, flags=re.IGNORECASE).strip()


def _bot_alias_pattern():
    return '|'.join(re.escape(alias) for alias in BOT_MENTION_ALIASES)


def _remove_invisible_chars(text):
    return re.sub(r'[\ufeff\u200b\u200c\u200d]', '', str(text or ''))
