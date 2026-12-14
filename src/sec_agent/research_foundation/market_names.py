"""Shared display names for the existing market watchlist.

These are search hints. A match does not identify an issuer for financial evidence.
"""

US_STOCKS = (('MSFT', '微软'), ('NVDA', '英伟达'), ('AAPL', '苹果'), ('GOOGL', '谷歌'), ('AMZN', '亚马逊'),
 ('META', 'Meta'), ('AMD', '超威半导体'), ('AVGO', '博通'), ('TSM', '台积电 ADR'), ('TSLA', '特斯拉'))

CN_STOCKS = (('sh', '600519', '贵州茅台'), ('sz', '300750', '宁德时代'), ('sh', '601318', '中国平安'),
 ('sh', '600036', '招商银行'), ('sz', '002594', '比亚迪'), ('sh', '688981', '中芯国际'),
 ('sz', '000858', '五粮液'), ('sh', '601398', '工商银行'))

HK_STOCKS = (('0700', '腾讯控股'), ('9988', '阿里巴巴'), ('3690', '美团'), ('1810', '小米集团'), ('0005', '汇丰控股'),
 ('0941', '中国移动'), ('1211', '比亚迪股份'), ('9618', '京东集团'))

# Short forms used by the companies on their Chinese sites. Only expand a
# symbol resolved to one company in the current library. These are history
# search hints, independent of the watchlist. Keep ambiguous names distinct
# (e.g. HPE versus HP, and Super Micro Computer versus AMD).
HISTORY_NAMES: tuple[tuple[str, str], ...] = (
    ('000660.KS', '海力士'),
    ('AMAT', '应用材料'),
    ('ASML', '阿斯麦'),
    ('CSCO', '思科'),
    ('DELL', '戴尔'),
    ('HPE', '慧与'),
    ('INTC', '英特尔'),
    ('KLAC', '科磊'),
    ('LRCX', '泛林'),
    ('MU', '美光'),
    ('ORCL', '甲骨文'),
    ('SMCI', '超微电脑'),
    ('VRT', '维谛'),
)
