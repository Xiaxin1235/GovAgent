"""Conservative Chinese wording checks for R3. These never approve publication.

Split at sentence boundaries before testing polarity. A warning may contain a
comma ("解读时，需谨慎"), but unrelated sentences cannot supply the missing half.
"""

from __future__ import annotations

import re
import unicodedata


def _sentences(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[ \t*_\u200b]+", "", text)
    for sentence in re.split(r"[。!;\n\r]+|(?<=\?)", text):
        if (
            sentence
            and not sentence.endswith("?")
            and not re.search(r"是否|能否|有无|要不要", sentence)
        ):
            yield sentence


_CARE = r"(?:谨慎|审慎|慎重)"
_INTERPRET = r"(?:解读|解释|看待|比较|对比|理解|分析|解说|诠释|引用|外推)"
_SAMPLE = r"(?:样本(?:规模|数量|数|量)?|学校数(?:量)?|校数|参评学校|有效学校|覆盖学校)"
_SMALL = re.compile(
    rf"小样本|{_SAMPLE}(?:为|仍|相对|总体|明显|确实|比较|也|均)?"
    r"(?:偏小|较小|很小|太小|过小|太少|很少|偏少|较少|有限|不足|过少|小(?=$|[,、:]))"
    rf"|{_SAMPLE}[^,]{{0,8}}(?:低于|少于|小于|不足)(?:30|三十)所"
)
_CAUTION = re.compile(
    rf"{_CARE}(?:地)?{_INTERPRET}|"
    rf"{_INTERPRET}[^,]{{0,12}}?,?(?:仍|均|请|务必|建议|应当|需要|须|需|要|宜|应|请务必)?"
    rf"(?:保持|予以|格外|特别|尤为|更加|多加|十分)?{_CARE}"
)
_LIMIT = re.compile(
    r"(?:样本|学校数|参评校|有效校|仅.{0,6}所学校).{0,36}?"
    r"(?:仅供参考|不宜(?:外推|推广)|不能(?:代表|外推)|(?:容易|易|可能)受(?:到)?个别学校.{0,10}影响)"
)
_DENIAL = re.compile(
    rf"(?:勿|无需|无须|不用|不必|没必要|没有必要|不需(?:要)?|不应|不宜|不建议|不要求|不再|不够|并不|不(?={_CARE}))"
    rf"[^,]{{0,10}}{_CARE}|"
    rf"(?:并非|不是|没有|不存在|并无|未发现|无须)[^,]{{0,7}}(?:小样本|{_SAMPLE}(?:偏小|不足|较少))|"
    rf"{_SAMPLE}(?:并|并非)?(?:不小|不少|不低于|不偏小|不算小)|"
    r"小样本(?:提醒|提示|警告)?(?:已)?(?:取消|关闭|省略|不适用|不存在)|"
    rf"(?:{_SAMPLE}|小样本|{_CARE})[^,]{{0,16}}(?:说法|观点|判断|提醒)(?:并)?(?:不成立|错误|有误)|"
    r"(?<!不)(?<!未)(?:可以|能够|可)(?:直接|放心|任意|随意)(?:外推|推广至全部|推及全体)"
)
_LARGE = re.compile(rf"{_SAMPLE}[^,]{{0,4}}(?:充足|充裕|充分代表|足够|较大|很大|充分$)")
_NOT_ASSERTED = re.compile(
    r"不能|并非|不足以|无法|没有依据|不可|未必|不够|并不|并不能|不代表|不说明|不算|不$"
)


def has_small_sample_warning(text):
    positive = False
    for sentence in _sentences(text):
        if _DENIAL.search(sentence):
            return False
        for clause in sentence.split(","):
            for match in _LARGE.finditer(clause):
                if not _NOT_ASSERTED.search(clause[: match.end()]):
                    return False
        if _SMALL.search(sentence) or _CAUTION.search(sentence) or _LIMIT.search(sentence):
            positive = True
    return positive


_SCHOOL = (
    r"(?:单校|单所学校|单个学校|某(?:一|1)?所学校|某校|一所学校|具体学校|学校个体|"
    r"特定学校|个别学校|各校|该校|这所学校|学校(?:的)?(?:身份|信息|得分|分数|成绩|数据|名称))"
)
_EXPOSURE = (
    r"(?:反推|倒推|反算出|推算出|差减推得|还原|推断出|暴露|泄露|泄漏|间接识别|直接识别|识别出|推知)"
)
_RISK = re.compile(
    rf"(?:重|再)识别(?:出)?[^,]{{0,8}}(?:风险|可能)|"
    rf"{_EXPOSURE}[^,]{{0,14}}{_SCHOOL}|{_SCHOOL}[^,]{{0,12}}{_EXPOSURE}|"
    r"(?:直接|间接)识别(?:到|出)?学校|(?:可|可能|易)被(?:重新|再次)?识别出?具体学校"
)
_RISK_DENIAL = re.compile(
    r"(?:没有|不存在|并无|毫无|绝无|无须|无需|没必要|不必|不用|不涉及|不会|不能|不可能|"
    r"不可(?:能)?|无法|不致|不具备|未[作提说明见发]|不构成|不含|未能|不再|并非|不是|"
    r"不产生|无任何|无(?=(?:学校|单校|重识别|再识别|泄露|暴露)))"
    r"[^,]{0,16}(?:识别|泄露|泄漏|反推|推断|推算|推得|反算|还原|倒推|暴露|风险)|"
    rf"(?:{_EXPOSURE}|(?:再|重)识别)[^,]{{0,14}}(?:风险|可能性|说法|观点|判断)"
    r"(?:已|已被|已完全|并)?(?:消除|排除|为零|不存在|不成立|有误)|"
    r"(?:重识别|再识别)风险(?:提醒|提示)(?:已)?(?:取消|关闭|省略)"
)


def has_disclosure_warning(text):
    """Require an affirmative warning about re-identification or disclosure.

    A report-wide warning may serve several tiny cells. This wording check
    neither proves complete per-cell coverage nor protects the values itself.
    """
    positive = False
    for sentence in _sentences(text):
        # “不能排除” conveys residual risk, as opposed to denying that risk.
        sentence = re.sub(r"(?:不能|无法|难以|不可)排除", "可能", sentence)
        if _RISK_DENIAL.search(sentence):
            return False
        if _RISK.search(sentence):
            positive = True
    return positive
