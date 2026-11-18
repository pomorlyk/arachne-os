"""Conservative checks for provenance and consistency of imported order drafts."""
from decimal import Decimal, InvalidOperation
import re

_UNIT = r'(?:把|台|张|套|件|片|块|吨|辆|柜|箱|批|个|单位|份|瓶|盒|支|克|千克|公斤)'

def order_gaps(text, draft, forwarded):
    gaps = []
    quantities = re.findall(rf'([+\-]?[0-9][0-9,.]*)\s*{_UNIT}', text)
    if not forwarded:
        gaps.append('客户确认原文')
    if len(quantities) != 1:
        gaps.append('单一商品的明确数量')
    if re.search(r'(?:\.\.\.|…|[、,，]\s*$)', text):
        gaps.append('完整的订单原文')
    for label, field in [('客户', 'customer_name'), ('商品型号', 'product_name')]:
        value = str(draft.get(field) or '')
        if not value or (value not in text and (field != 'product_name' or value.split('-')[0] not in text)):
            gaps.append(label)
    if re.search(rf'(?:不是|并非|不要|取消)\s*\d+\s*{_UNIT}', text):
        gaps.append('确认有效的商品数量')
    if len(quantities) == 1 and (
        not re.fullmatch(r'[0-9]+', quantities[0]) or
        Decimal(quantities[0]) != draft.get('quantity')
    ):
        gaps.append('一致的商品数量')
    if re.search(r'(?:不是|并非|不(?:是|按|要)|不要|取消|错误的|错(?:误)?为)\s*(?:单价|每件|每套|总价|总额|合计)|(?:单价|每件|每套|总价|总额|合计)\s*(?:不是|并非|不为|不等于|有误)', text):
        gaps.append('明确有效的单价和总额')
    # The current draft schema can represent one quantity, one price and one
    # total. Price adjustments and foreign currencies require separate fields.
    if re.search(r'(?:[0-9一二三四五六七八九十点.]+\s*折|折扣|优惠|满减|减免|另加|另收|另计|折后|附加费)', text):
        gaps.append('可逐项核对的价格调整')
    if re.search(r'(?:美元|美金|欧元|英镑|港币|日元|USD|EUR|GBP|HKD|JPY|[$€£])', text, re.I):
        gaps.append('可核验的币种')
    try:
        unit = Decimal(str(draft.get('unit_price')))
        total = Decimal(str(draft.get('total_amount')))
        qty = Decimal(str(draft.get('quantity')))
        if not all(x.is_finite() and x > 0 for x in (unit, total, qty)) or unit.as_tuple().exponent < -2 or total.as_tuple().exponent < -2 or unit * qty != total:
            gaps.append('一致的单价、数量和总额')
        for label, expected in [(r'(?:单价|每(?:件|套|台|把|张|片))', unit), (r'(?:总价|总额|合计|订单金额)', total)]:
            values = re.findall(label + r'\s*[:：]?\s*[¥￥]?\s*([^\s元，；;。]+)', text)
            if any(not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?', v) or Decimal(v.replace(',', '')) != expected for v in values):
                gaps.append('与原文一致的单价和总额')
    except (InvalidOperation, ValueError, TypeError):
        gaps.append('有效的单价、数量和总额')
    return list(dict.fromkeys(gaps))


def price_evidence(text, draft, accessible_balls):
    """Resolve price from explicit source text or an accessible active DATA catalog."""
    from core.claim_gate import digest_ref
    label = r'(?:单价|每(?:件|套|台|把|张|片)|总价|总额|合计|订单金额)'
    if re.search(label, text):
        # order_gaps verifies every explicit numeric price against the draft.
        matches = re.findall(label + r'\s*[:：]?\s*[¥￥]?\s*([^\s元，；;。]+)', text)
        if not matches or any(not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?', item) for item in matches):
            return None, '有效的明确报价'
        return {'kind': 'source_text', 'source_ref': digest_ref(text)}, None
    matches = []
    for ball in accessible_balls:
        if ball.ball_type != 'DATA' or ball.status != 'ACTIVE':
            continue
        for seg in re.split(r'[；;\n]+', ball.content):
            pm = re.search(r'([A-Za-z0-9\u4e00-\u9fa5\-]{2,20})：[^¥\d]{0,16}[¥￥]?\s*(\d[\d,]*(?:\.\d+)?)', seg)
            if not pm:
                continue
            name = pm.group(1).strip()
            short = name.split('-')[0].strip()
            if name != str(draft.get('product_name') or '') or not (name in text or (len(short) >= 2 and short in text)):
                continue
            try:
                raw = pm.group(2)
                if not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?', raw):
                    continue
                matches.append((Decimal(raw.replace(',', '')), ball))
            except InvalidOperation:
                continue
    if not matches or len({price for price, _ in matches}) != 1:
        return None, '可核验且一致的报价目录或客户明确报价'
    price, ball = matches[0]
    try:
        if price != Decimal(str(draft.get('unit_price'))):
            return None, '与报价目录一致的单价'
    except (InvalidOperation, TypeError, ValueError):
        return None, '有效的报价'
    return {'kind': 'catalog', 'ball_id': ball.ball_id, 'version': ball.version,
            'content_ref': digest_ref(ball.content)}, None
