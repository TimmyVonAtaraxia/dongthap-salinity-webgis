"""Readable structure names. The source package is not edited: names are cleaned when shown.

Some source rows were typed with TCVN3 or VNI fonts, others carry stray brackets and spacing. Only mechanical repairs
are made here; a name is never guessed or merged with another one.
"""
import re
import unicodedata
from functools import lru_cache

_TCVN = dict(zip(
    '¸µ¶·¹¨¾»¼½Æ©ÊÇÈÉËÐÌÎÏÑªÕÒÓÔÖÝ×ØÜÞãßáâä«èåæçé¬íêëìîóïñòô\xadøõö÷ùýúûüþ®¡¢£¤¥¦§',
    'áàảãạăắằẳẵặâấầẩẫậéèẻẽẹêếềểễệíìỉĩịóòỏõọôốồổỗộơớờởỡợúùủũụưứừửữựýỳỷỹỵđĂÂÊÔƠƯĐ'))
# signs that a correctly typed Vietnamese name never contains
_TCVN_SIGN = re.compile('[¸µ¶·¹¨¾»¼½©ª«¬®¡¢£¤¥¦§\xad×Þß÷þÐ]|(?<=[a-z])[ÑÕ]|\\b[A-Za-z]{0,3}[ih][ÒÓÔÖÝ]|(?<=[A-Za-z])Ø')

_TONES = {'ù': '\u0301', 'ø': '\u0300', 'û': '\u0309', 'õ': '\u0303', 'ï': '\u0323'}
_ROOF = {'â': '', 'á': '\u0301', 'à': '\u0300', 'å': '\u0309', 'ã': '\u0303', 'ä': '\u0323'}
_BREVE = {'ê': '', 'é': '\u0301', 'è': '\u0300', 'ú': '\u0309', 'ü': '\u0303', 'ë': '\u0323'}


def _vni_table():
    table = {'ñ': 'đ', 'ô': 'ơ', 'ö': 'ư', 'æ': 'ỉ', 'ó': 'ĩ', 'ò': 'ị', 'î': 'ỵ'}
    for vowel, plain in (('a', 'a'), ('e', 'e'), ('o', 'o'), ('u', 'u'), ('y', 'y'), ('ô', 'ơ'), ('ö', 'ư')):
        table.update({vowel + mark: plain + tone for mark, tone in _TONES.items()})
    for vowel in 'aeo':
        table.update({vowel + mark: vowel + '\u0302' + tone for mark, tone in _ROOF.items()})
    table.update({'a' + mark: 'a\u0306' + tone for mark, tone in _BREVE.items()})
    table = {key: unicodedata.normalize('NFC', value) for key, value in table.items()}
    return table | {key.upper(): value.upper() for key, value in table.items()} | {
        key[0].upper() + key[1:]: value.upper() for key, value in table.items() if len(key) == 2}


_VNI = _vni_table()
_VNI_PATTERN = re.compile('|'.join(sorted(map(re.escape, _VNI), key=len, reverse=True)))
_VNI_SIGN = re.compile('[ñÑöÖæåäëïøûü]|[aeouyôöAEOUYÔÖ][ùõÙÕØ]|[aeoAEO][âÂ]|[aA][êáàéèúÊÁÀ]|[eE][áàãÁÀ]')


def _decode(text):
    if _TCVN_SIGN.search(text):
        convert = lambda word: ''.join(_TCVN.get(c, c) for c in word)
    elif _VNI_SIGN.search(text):
        convert = lambda word: _VNI_PATTERN.sub(lambda m: _VNI[m.group()], word)
    else:
        return text
    # words already typed in Unicode (they hold characters outside Latin-1) stay as they are
    return ' '.join(word if any(ord(c) > 0xFF for c in word) and not _TCVN_SIGN.search(word) else convert(word)
                    for word in text.split(' '))


# rows damaged beyond a rule
_REPAIRED = {
    'cCốốnngg) Chợ D800': 'Cống Chợ D800',
    '(CốngtrònbờĐôngkênhAn Long2 -đườngnước cống Ngọn kênh Thủy)': 'Cống tròn bờ Đông kênh An Long 2 - đường nước cống Ngọn kênh Thủy',
    'Cống Loä ÑTä847 M.Nam I. GT': 'Cống Lộ ĐT 847 M.Nam I. GT',
}


_GLUED = re.compile('(cống|tròn|hở|ngầm|bờ|kênh|đường|nước|ranh|đầu|tuyến|điển|hình|tạo|nguồn|nâng|cấp|chữa|thủy|lợi|đất)', re.IGNORECASE)


def _separate(text):
    """Spaces lost in the source: 'CốngtrònbờTâykênh'. A Vietnamese syllable never exceeds seven letters."""
    def split(match):
        word, spaced = match[0], ''
        for index, char in enumerate(word):
            if index and char.isupper() and word[index - 1].islower() and word != 'RôBe':
                spaced += ' '
            spaced += char
        parts = [_GLUED.sub(r' \1 ', part) if len(part) > 7 or re.match('cống(tròn|hở|ngầm)|thủylợi', part, re.IGNORECASE) else part
                 for part in spaced.split(' ')]
        return ' '.join(parts)
    text = re.sub(r'[^\W\d_]{4,}', split, text)
    text = re.sub(r'\b(?:(tây|đông|bắc|nam|đầu)(?=kênh)|dã(?=chiến)|tuyến(?=bờ)|cống(?=ông\b)|sữa(?=chữa))', r'\g<0> ', text, flags=re.IGNORECASE)
    return re.sub(r'(?<=[^\W\d_A-Z]{2})(?=\d)', ' ', text)


def _tidy(text):
    text = ' '.join(text.split())
    text = re.sub(r'\(\s+', '(', re.sub(r'\s+([),;])', r'\1', text))
    text = re.sub(r'(?<=[^\s(])\(', ' (', text)
    text = re.sub(r'\s+-\s*|\s*-\s+', ' - ', text)
    # a second capital typed by mistake: NHỏ, BÌnh
    text = re.sub(r'\b[^\W\d_]{3,}', lambda m: m[0][0] + m[0][1:].lower() if m[0][:2].isupper() and m[0][2:].islower()
                  and m[0][1] in 'HÀÁÂÌÍÒÓÔÙÚÝ' else m[0], text)
    return re.sub(r',(?=[^\W\d])', ', ', text).strip(' -,;')


@lru_cache(maxsize=8192)
def clean_name(name):
    if name in _REPAIRED:
        return _REPAIRED[name]
    text = _tidy(_decode(unicodedata.normalize('NFC', name)))
    if text.startswith('(') and text.endswith(')') and text.count('(') == 1:
        text = text[1:-1]
    if '(' not in text:
        text = text.replace(')', '')
    if text.count('(') > text.count(')'):
        text += ' …)'   # the source cell was cut off
    text = re.sub(r'\)(?=\w)', ') ', text)
    text = re.sub(r'-(?=đường nước)', ' - ', _separate(text), flags=re.IGNORECASE)
    text = re.sub(r'\bĐN\b\.?', 'đường nước', text)
    text = re.sub(r'\b[Tt]r\.?\s*(b[ơô]m|B)\b', 'trạm bơm', text)
    text = re.sub(r'\b[Kk]\.\s*(?=\w)', 'kênh ', text)
    text = re.sub(r'^công (?=(hở|tròn|hộp|ngầm)\b)', 'cống ', text, flags=re.IGNORECASE)
    text = _tidy(text)
    return text[:1].upper() + text[1:] if text else name


# abbreviated communes that have a single reading inside their own district
_COMMUNES = {'Tân K Trung': 'Tân Khánh Trung', 'Tân K Đông': 'Tân Khánh Đông', 'Tân P Đông': 'Tân Phú Đông'}


@lru_cache(maxsize=2048)
def clean_locality(locality):
    if not locality or locality == 'Chưa chọn địa bàn':
        return ''
    parts = []
    text = re.sub(r'\s*-\s*(?=(huyện|tx|tp)\b)', ' · ', unicodedata.normalize('NFC', locality), flags=re.IGNORECASE)
    for part in text.split(' · '):
        part = re.sub(r'^ư ', '', _tidy(_decode(part)))
        key = ' '.join(part.replace('.', ' ').split())
        part = _COMMUNES.get(key, part)
        part = re.sub(r'^(HUYỆN|THÀNH PHỐ|THỊ XÃ) (.+)$', lambda m: f'{m[1].lower()} {m[2].title()}', part)
        parts.append(part)
    return ' · '.join(parts)
