# 只读规划器 · 仅在多入口或复杂优惠时用

这不是新一轮搜索。桌面助手已用内置联网搜索取得线索时，直接复用它们；简单任务按[技能](../.agents/skills/shopping-executor/SKILL.md)维护短表即可。工具本身离线，不联网、不操作账号、不改变语音宿主权限。

```powershell
python -m shopping plan examples/plan.fixture.json
```

输入沿用 [compare](../examples/compare.fixture.json) 的 `request`、`checks`、`offers`，加可选的 `leads`、`events`。[完整示例](../examples/plan.fixture.json)是模拟数据。金额为整单整数分；真实任务用 `data_source: "browser"`，不传 `now`。日期为中国本地 YYYY-MM-DD，商城观测时间为 Unix 秒。只留脱敏字段，不存账号或含凭据的链接。

## 同一张表如何更新

- **最初**可只有 `request` 和 `leads`。一条线索填 `platform`、商品号 `sku`、`entry`（活动入口及券组，默认商品页）、`date`、来源 `source`、限制 `terms`、预计 `price_fen`；有独立官方入口可附 `url`。仅核过同款、同数量及配送口径才标 `same_item: true`。有明确有效期才填 `until`，否则只当日参加排序。无商品号、未核同款只作补搜线索。
- **合并**按平台、商品号及入口券组去重。对同一入口用统一名称；不同活动卡、店铺或互斥券组分别命名。转载不增加优先级。按预计整单价排序，同价优先有官方入口的行。来源链接不等于购买入口，不能拿裸商品链接替换活动路径。
- **试算**有明确兼容的优惠组合时，可用 [plan-deal](deals.py) 的 `deal: {product_subtotal_fen, baskets}` **替代** `price_fen`，不能在折后价再扣券。默认只试单买；用户允许时 `request.allow_filler: true` 才纳入凑单。结果是待核方案，不是领取或加购许可。
- **针对性补核**有具体、可能逆转排名的优惠时，用 `pending` 写待核条件；核完删除。商城观察中单张 `conditional` 券面额足以改变排名时也保留一条核资格提示，不叠加猜测、不改当前金额。某券失败但同入口还有其他组合，可将该券 `eligible` 改为 `false` 再试算，不重搜。
- **回填**商城观察仍写 `offers`，同路径沿用同一 `entry`，每次观察使用独立 `id`。只用最新有效观察，只有通过金额、库存、配送、预算等核对的订单预览能进入 `best_checkout`。当前券失效等确定失败时给原行加 `failed: "券已领完"`；整个平台需验证则记 `checks` 为 `blocked`。写入结果不明不能当作普通失败换路重试。
- **下一步**只取 `queue` 第一条；失败时直接接下一条，只有出现新证据才重算。缺平台看 `missing`，受阻看 `blocked`。不比当前已核结算便宜的估价暂缓（`deferred`），不声称核实过；新优惠使其可能胜出时再纳入。计划不授予任何写入权限。

## 买点只算一次

历史样本沿用同一行，标 `history: true`；已过明确截止日的价格也只作历史。仅在有证据表明资格、费用等条件可比时标 `comparable: true`；不明确的低价或专享价归 `conditional_history`。只说「本次找到的历史好价」，不是全网史低。没有来源、日期或准确价格不填，不从优惠公式推算历史成交。

官方已公布且适用的活动可在 `events` 填 `platform, name, date, source, applicable: true`；来源必须为对应商城 HTTPS 公告，传入前人工或助手核实适用品类及时间。没有公告时 618、双11、双12 **仅为日历提醒**。优先用户时限（`request.urgent`、`request.wait_days`，默认 14 天）。`timing.gap_fen` 是当前结算减可比历史价，不是保证可省金额。差距不到当前价的 5% 不鼓励等待；差距明显且临近相关活动才提示复查。无结算或还有低价待核时先核价。
