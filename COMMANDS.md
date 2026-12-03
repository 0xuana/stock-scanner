# 数据更新与 MACD 筛选

当前命令使用两个独立 Python 包：`stock_updater` 负责数据获取和缓存，`stock_calculator` 负责离线计算与报表。共同依赖 `stock_scanner` 的缓存、指标和周期函数；在同一仓库安装即可。旧的 Python `run_scan` API 保留兼容，以下三个脚本使用新流程。

## 脚本内修改筛选条件

直接修改 `scripts/calculate-stock-data.sh` 或 `scripts/run-stock-scanner.sh` 顶部的 `FILTER_ARGS` 数组即可。参数旁附有中文说明：在行首加 `#` 停用，删除 `#` 启用，修改数字即可调整范围。两个脚本分别保存自己的配置。

默认配置是：月线最近五根柱金叉或即将金叉，日线和周线只展示；连续收敛次数为 3，预计交叉柱数上限为 2。修改后直接运行即可：

```bash
./scripts/calculate-stock-data.sh
# 或先更新再计算
./scripts/run-stock-scanner.sh
```

例如，将 `--monthly-bars 0 4` 改成 `--monthly-bars 0 2`，就变成最近三根月柱；注释掉 `--monthly-upcoming`，就只接受已经发生的金叉。启用示例行 `--weekly-bars 0 4`，会额外要求周线最近五根柱金叉。

命令行参数仍可附加。重复数值或范围参数以命令行为准；其他默认周期和开关继续生效。如需完全自行指定过滤条件，首个参数使用 `--no-script-filters`。下方显式参数示例都使用此开关，避免叠加脚本默认条件。Python 模块入口仍只使用命令行参数。

## 三个脚本

```bash
# 仅更新，不要求过滤条件
./scripts/update-stock-data.sh

# 只计算：月线最近五根柱金叉，周线只展示
./scripts/calculate-stock-data.sh --no-script-filters --monthly-bars 0 4 --weekly

# 更新成功后计算：月线最近五根柱金叉或者即将金叉；同时要求周线最近五根柱金叉
./scripts/run-stock-scanner.sh --no-script-filters --monthly-bars 0 4 --monthly-upcoming --weekly-bars 0 4 --daily
```

三个脚本均支持 `--help` 和 `stop`。日志分别是 `logs/update.log`、`logs/calculate.log`、`logs/all.log`。组合脚本遇到个别股票更新失败会记录并跳过这些股票，继续计算其余股票；本次更新失败的股票不会使用旧缓存参加组合筛选。仅更新命令存在失败时返回非零退出码；组合命令以剩余股票的计算结果决定退出码。首次使用新入口需要运行更新，以建立股票名称元数据 `stocks.parquet`；原有逐股缓存会继续增量使用。

也可以直接运行：

```bash
.venv/bin/python -m stock_updater --help
.venv/bin/python -m stock_calculator --help
.venv/bin/python -m stock_scanner.scanner --help
```

重新安装项目后也提供 `a-share-data-update`、`a-share-macd-calculate` 和 `a-share-macd-scan` 命令。

## 周期参数

`daily`、`weekly`、`monthly` 分别表示日、周、月。下面以月线为例，其他周期将参数前缀替换即可。

| 参数 | 意义 |
| --- | --- |
| `--monthly` | 仅输出月线信息，不过滤 |
| `--monthly-bars 0 4` | 当前柱至前四根柱内曾发生金叉，两端包含 |
| `--monthly-bars 2 6` | 前二至前六根柱内曾发生金叉，两端包含 |
| `--monthly-dates 2026-01-01 2026-11-30` | 指定日期区间曾发生金叉，两端包含 |
| `--monthly-upcoming` | 包含即将金叉，单独使用时只匹配即将金叉 |
| `--monthly-bullish` | 额外要求当前 DIF ≥ DEA；可单独作为过滤条件 |

设置任一周期条件会自动选择该周期，不需要再写 `--monthly`。未选择的周期不输出。

同一周期的历史金叉与即将金叉取“或”，不同周期取“且”。同一周期同时指定柱数和日期范围时，要求同一次金叉同时落在两个范围内。范围搜索会检查历史所有金叉；输出列始终展示最近一次金叉，它可能比指定范围更新。

忽略脚本默认配置后，仅提供 `--daily --weekly --monthly` 不算过滤条件，计算或组合命令会在开始前拒绝执行。数据更新命令不受此限制。原有硬编码金叉组合和三月涨幅条件不会自动应用到新流程。

## 即将金叉

沿用 MACD(10, 20, 8)，默认要求：

1. 最近四根柱中 DIF 均低于 DEA，当前尚未金叉。
2. `DEA − DIF` 连续三次柱间变化都缩小。
3. 当前 DIF 高于前一根柱的 DIF。
4. 当前间距除以最近三次的平均收敛速度，不大于两根柱。

`--convergence-steps 3` 调整连续收敛次数，`--upcoming-horizon 2` 调整预计交叉柱数上限。它们同时作用于所有选中的周期。少于所需柱数时不认定即将金叉。

```bash
./scripts/calculate-stock-data.sh --no-script-filters --daily-bars 0 10 --daily-upcoming \
  --weekly --monthly --convergence-steps 3 --upcoming-horizon 2
```

该估算描述近期收敛趋势，不保证未来实际金叉。最新周柱和月柱包含当前未结束周期的数据，因此信号可能随行情变化。日期使用柱中最后一个实际交易日；柱数使用已有 K 线位置，不按自然日或自然周补齐。

## 输出

默认输出到 `results/`，文件名统一为“上海时间戳_周期条件”。例如：

```text
20261203-123000_D-W_0_4-M_0_4_t.html
20261203-123000_D-W_0_4-M_0_4_t.csv
20261203-123000_D-W_0_4-M_0_4_t.parquet
```

上述例子表示：日线仅展示，周线最近五柱金叉，月线最近五柱金叉或即将金叉。编码固定按 D（日）、W（周）、M（月）排序，用 `-` 连接所有选中周期：

| 周期设置 | 文件名片段 |
| --- | --- |
| 仅展示日线和月线 | `D-M`（展示本身不算过滤，执行仍需至少一条过滤条件） |
| 月线前 0～4 柱金叉 | `M_0_4` |
| 月线前 0～4 柱金叉或即将金叉 | `M_0_4_t` |
| 月线只筛即将金叉 | `M_t` |
| 月线按日期范围筛选 | `M_dates_20260101_20261130` |
| 月线当前 DIF ≥ DEA | `M_bull` |

`t` 表示 trend；不包含趋势时没有这个后缀。柱数范围、日期范围、`t`、`bull` 可同时出现。收敛次数、预计交叉柱数等完整参数仍记录在 HTML 报告内。

筛选结果使用上述文件名，并提供 HTML、CSV、Parquet；所有计算成功的股票使用相同前缀加 `_all.csv`、`_all.parquet`；计算失败记录加 `_failures.csv`、`_failures.parquet`。同一秒相同条件重复运行会追加 `-02` 等序号。新流程不再覆盖固定名字的 latest/matched 文件；已经存在的历史文件不自动删除。更新失败仍记录在 `update_failures.csv`。

每个选中周期输出“上次金叉时间、金叉距今柱数、状态”。当前柱发生金叉记为 `0`。仅靠即将金叉条件通过该周期时，时间为字符串 `-1`，柱数为整数 `-1`；历史金叉窗口与即将金叉同时满足时优先展示真实历史金叉。无历史金叉显示空值。历史上发生过金叉、但现在 DIF 低于 DEA 时，状态显示“金叉后已死叉”。

HTML 使用中文表头，支持点击列名排序和点击股票名称打开行情。报表生成不请求外部网站。

## 通用参数

- `--data-dir`：缓存目录，默认读取 `.env` 中 `DATA_STORAGE_DIR`，未设置时为 `data`。
- `--results-dir`：结果目录，默认 `results`。
- `--start`、`--end`：数据区间，默认从 2018-01-01 至上海时区当天。计算只使用该区间内的缓存重新计算指标，改变起点可能影响 EMA 初始化。
- `--include-st`：包含 ST 与 *ST，更新与计算默认排除。
- `--limit`：按股票顺序限制处理数量。
- 更新和组合命令另支持 `--workers`、`--timeout`、`--retries`、`--rate`、`--data-source`。
- `--retries` 沿用原参数名，但数值表示总尝试次数：默认 `2`（首次请求 + 一次重试），可设为 `1` 关闭重试，不允许超过 `2`。Python Provider API 也会将次数限制在 1～2。
- 默认腾讯数据获取失败后只降级到 AkShare 一次；不会先轮询所有腾讯入口再让 AkShare 多次重试。直接选择 AkShare 时首次失败后再试一次。无备用源的 TencentProvider 最多尝试两个入口。

计算可完全离线运行；缓存缺失或区间内无数据会记录为失败，并返回非零退出码。只有执行更新才会获取数据。现有旧流程生成的其他文件不会自动清理，以免删除已有结果。

## 腾讯或东方财富不可用时补更

可选择已接入的独立日线源：沪深市场使用 BaoStock，北交所使用新浪。股票名单仍使用 AKShare 的股票列表接口。安装依赖后运行：

```bash
./scripts/update-stock-data.sh --data-source baostock --latest-only --end 2026-12-02 --workers 4 --rate 12
```

`--end` 改成需要补齐的最近完整交易日。`--latest-only` 表示已有缓存只向后更新，不请求首条缓存之前的历史；没有缓存的股票仍从 `--start` 下载。该选项不会删除已有数据。BaoStock 连接必须串行使用，内部通过锁保证查询和分页不交错；新浪北交所请求限制为每秒一次。两种来源均读取不复权价格；成交量统一换算为手，成交额保留元，以匹配既有缓存。

更新失败最多再试一次，随后记录在 `update_failures.csv`。日志可通过 `--log-file logs/recovery.log` 单独保存。该数据源支持盘后更新，不提供盘中即时日线；盘中补更请指定前一个完整交易日。
