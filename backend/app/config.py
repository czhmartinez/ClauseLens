from __future__ import annotations
from functools import lru_cache
from typing import Literal
from pydantic import BaseModel, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderConfig(BaseModel):
    name: str = "local"
    base_url: str = "http://localhost:11434/v1"
    api_key: str = ""
    model: str = "qwen2.5"
    timeout_seconds: float = 180.0
    max_retries: int = 2
    is_external: bool = False
    api_style: Literal["chat", "responses", "anthropic"] = "chat"
    # 经网关（LiteLLM）时置 true：请求带 cache:{no-cache}，绕开网关响应缓存。
    # 审查每次都要真算——命中缓存会让"重新执行"拿回上次答案、对抗复核失去独立性。
    # 直连端点保持 false：OpenAI 等对未知字段会 400。
    no_cache: bool = False
    enabled: bool = True               # 前端可停用某档（停用→路由降级/报错，见 router.select_provider）
    deepseek_user_id_enabled: bool = False


# 生产用它 = 拿到仓库的人都能自己签一枚管理员 token。main.create_app 在 prod 下拒绝启动，见那里。
DEFAULT_JWT_SECRET = "dev-secret-change-me-please-set-32+bytes-secret"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", env_nested_delimiter="__", extra="ignore")
    app_name: str = "ClauseLens 合同审查与起草"
    environment: str = "dev"
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/clauselens"
    # 审查互斥与全站重活闸的唯一协调服务。空 / __FILL_ME__ 时重活失败关闭；不退回进程内锁。
    # 集群内：redis://contract_review:<口令>@redis-master.data:6379/0
    # key 前缀 contract_review:，对上 Redis ACL ~contract_review:*
    redis_url: str = ""
    price_tax_tolerance: float = 0.01
    deposit_max_ratio: float = 0.10
    date_tolerance_months: int = 2
    gate_block_only_high_severity: bool = True
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    cors_origin_regex: str = r"http://(localhost|127\.0\.0\.1):\d+"
    # 本地档默认禁用：一般国内合同走 domestic，正常零接触 local；涉密/海外敏感需手动到「系统设置」启用
    # 本地档（守红线2 同时避免初次部署没本地推理也跑得起来）。这是默认值——前端 /settings 可改、保存持久化。
    local_provider: ProviderConfig = ProviderConfig(name="local", base_url="", model="", is_external=False, enabled=False)
    domestic_provider: ProviderConfig = ProviderConfig(name="domestic", base_url="", model="", is_external=True, enabled=False)
    frontier_provider: ProviderConfig = ProviderConfig(name="frontier", base_url="", model="", is_external=True, enabled=False)
    # 对抗复核异构档（SPEC-19 v2，2026-08-19 产品决策拍板）：挑战者/猎人用与主审不同源的模型执行，
    # 避免同源模型集体盲从（跨模型对抗实证收益更高）。默认未配置+停用 → 对抗回退主审路由（同构）。
    # 红线2：涉密/海外敏感 + 异构档 is_external=True → 不使用异构，回退合规端点并明示（同构）；
    # is_external=False（本地/另一合规国产）→ 涉密亦可用。配在 /settings provider 卡，保存即生效。
    adversarial_provider: ProviderConfig = ProviderConfig(
        name="adversarial", base_url="", model="", is_external=True, enabled=False)
    trade_secret_allow_redacted_domestic: bool = False
    # L2 语义闸开关（§3.1，2026-09-18）：接入时对灰色地带做本地嵌入语义判别，仅升档提示不自动改判。
    # 本地 bge 嵌入（红线2 不出境），置信不足/嵌入不可用自动降级回 L0 纯正则。默认开。
    semantic_gate_enabled: bool = True
    # L1 NER 召回增强开关（§3.1）：all_external 脱敏档追加本地 NER 补裸实体（人名/无后缀机构名/地名）。
    # 纯本地推理零外发（红线2），模型不可用自动降级纯正则（可降级）。默认开。
    ner_enabled: bool = True
    # L1 NER 模型下载开关：是否允许从 HF 下载 NER 模型到本机。默认关——只用已缓存模型，
    # 未缓存自动降级纯正则（不联网下载）；显式开才在首次用时下载（~776MB）。生产内网建议保持关。
    ner_model_download: bool = False
    # 集团主体名录（R-03）：主体名称含任一关键字即视为我方集团主体，用于判定我方买卖方向、
    # 收付款字段核对与合同类型方向校验。前端 /settings 可改（管理员），保存即生效。
    group_entity_keywords: list[str] = []
    # Deployment-specific provider tier. No provider is authorized by the software itself.
    # Enable only an endpoint explicitly approved for the deployment's data category.
    compliant_tier: str = "domestic"
    # 智能体编排后端开关（P3）。默认 openai_sdk（Bounded Agent，模型端点仍经分级路由）。
    # off=NoneBackend 纯确定性流水线可手动切回；红线2 守在「编排模型端点是否出境」，与选哪个 SDK 无关。
    agent_mode: Literal["off", "openai_sdk", "claude_sdk"] = "openai_sdk"
    # 内规 LLM 判定是否走 agent 编排（P5 接入）。默认关：内规判定无工具（tool_names=()），
    # agent Runner 编排纯增延迟（十几条×编排开销），直连 chat 结果等价；true 可回切验证。
    # 常法/起草/副驾的 agent 编排不受影响（带 search_law 工具，编排有实际价值）。
    agent_internal: bool = False
    # 常法 LLM 判定是否走 agent 编排。默认关=直连：grounding 解析器只认本地法条库 chunk_id，
    # agent 的 search_law 工具引用无法并入依据（未命中引用会被丢弃/派生兜底），工具轮次纯增延迟；
    # reviewer 自身在法条库未命中时已直调 web_search_law（fallback 路径），工具并非唯一查法条通道。
    # true 可回切验证（agent 语义与 P5 接入时一致）。起草/副驾不受影响。
    agent_legal: bool = False
    # 常法单次发给 LLM 的字符上限（正文 + 签约背景/OCR 上下文块合计；上下文块优先保留，见 outbound.prepare_outbound）。
    legal_max_chars: int = 6000
    # 常法依据派生相关性下限（审计 R-08）：LLM 未给依据时按议题重搜派生法条，须过下限才采用，
    # 否则不派生（依据留空、标待复核），避免把无关法条当依据展示。
    # 条件二选一：议题与候选条文的 bigram 命中数 >= ngram 下限，或检索分数 >= 分数下限（bge 余弦口径）。
    legal_derive_min_ngram_hits: int = 2
    legal_derive_min_score: float = 0.75
    # 长合同分段常法并发度（审计 R-09）。段间无依赖；真实端点并发调用，stub/测试串行。
    legal_orchestrate_concurrency: int = 3
    # 多智能体对抗复核（SPEC-19）。默认关。开启后法务可在审查页对常法发现做
    # 「挑战者逐条质疑 + 漏报猎人补漏 + 代码仲裁」对抗复核——显式触发（按钮），
    # 不自动跑不隐式烧 token。裁决只标注不删除；高危被驳回转「有争议·待法务裁决」；
    # 确定性执行器/内规判定零接触（红线1）；挑战者/猎人不带联网工具（红线2）；
    # 猎人新发现的法条依据永远由代码检索派生（红线3）；猎人排除内规维度（红线4）。
    adversarial_review: bool = False
    # 单份合同最多对抗复核几条常法发现（高>中>低优先，封顶 LLM 成本/延迟；仅配置文件可改）。
    adversarial_max_findings: int = 8
    # 内规判定并发度。规则间无依赖、执行器无共享状态、LLMClient 每次新建（线程安全）；
    # 结果保序（pool.map），前端/落库顺序不变。1=串行（原行为）。
    rule_concurrency: int = 8
    # 联网法条检索（P2 web_search_law）。默认 off：法条库空时常法保持 ungrounded（不编造，红线3）。
    # 开启后【仅"一般国内"合同】经外部 web_search 查真实法条+官方来源；涉密/海外敏感/含商业秘密
    # （需脱敏）一律禁外部联网（红线2 门控 + 合规：web_search 端点多在海外）。tier 指向支持
    # Responses web_search 的 provider（默认 frontier）。
    law_search_enabled: bool = False
    law_search_tier: str = "frontier"
    # 北大法宝 MCP（2026-08-24 接入，2026-09-09 改走 AI 网关）。境内权威法律数据服务
    # （法规语义检索+判例检索），返回带时效性/效力位阶/pkulaw.com 官方链接的真实原文。
    # 启用后优先于 Responses web_search 作为法条兜底、并作为判例检索 transport。
    # 调用打 LiteLLM ``/mcp-rest/tools/call``，用当前用户的网关 key；法宝 token 配在网关
    # MCP 服务 ``pkulaw`` 上，本服务不持有。没勾「经 AI 网关取 key」→ 如实降级不报错。
    pkulaw_enabled: bool = False
    pkulaw_token: str = ""  # 废弃：直连时代留下的，读了也不用。token 在网关。
    # 判例检索（case_search，元典 yd_case_search）。默认 off：常法不附加参考判例。
    # 开启后【仅"一般国内"合同】检索中国司法裁判案例作为「参考判例」附加展示——
    # **判例不是 grounding 依据**（法条才是），只帮法务理解司法实践倾向；
    # 涉密/海外敏感一律禁外部检索（红线2 门控）。查询只含案由/关键词，不含合同正文。
    case_search_enabled: bool = False
    # 图片 OCR（RapidOCR/onnxruntime 本地，跑 PP-OCR 系列 ONNX 模型；导入 docx 图片识别文字）。
    # 本地离线推理、不出境（红线2 友好，涉密亦可）；比 paddlepaddle 轻得多。
    # 默认开：装了 rapidocr 即生效，未装则自动降级为空（不报错）。OCR 文本仅作人工核对、不喂确定性执行器（红线1）。
    ocr_enabled: bool = True
    ocr_min_image_bytes: int = 3000                 # 跳过过小图片（图标/logo），省算力
    ocr_max_images: int = 60                         # 单个 docx 内嵌图片 OCR 张数上限（超出如实告警）
    # 参考水印形状的默认匹配阈值。扫描件画质不同，可由部署方根据样本调整。
    watermark_object_min: float = 0.75
    watermark_raster_min: float = 0.40
    # 扫描件 PDF 逐页 OCR 的页数上限与并行度（按 8核16G 单机实测特征定，见 core/ocr/pdf_scanned）。
    # 整本扫描件与混排 PDF 的扫描页共用这一页数上限。
    # 超过 ocr_max_pages 的页**不会被识别**，此时抽取层必须如实告知"仅识别前 N 页"（红线：
    # 静默截断会让系统基于残缺正文出审查结论，用户无从知晓）。
    ocr_max_pages: int = 150
    # OCR 并行线程数：RapidOCR 实测 1 线程 ~1GB / 2 线程 ~1.8GB / 4 线程 ~2GB（次线性，
    # onnxruntime 推理释放 GIL）。8核16G 上 4 线程是性价比拐点：约 3 倍速、仅多 1GB。
    # 小内存环境（≤4G）务必设回 1。环境变量 OCR_WORKERS 优先于本配置（兼容既有部署）。
    ocr_workers: int = 4
    # 上传文件体积上限（MB）。应用侧强制，不依赖网关配置——nginx/traefik/直连三种入口行为一致。
    # 50MB 对应扫描件约 150-250 页，与 ocr_max_pages 同一量级。
    max_upload_mb: int = 50
    # 文本修复（内容解析内涵扩充，2026-09）：抽取同轮 LLM 结合上下文修复 OCR/错别字——
    # 修复点经纯代码门控（原文 exact 校验、编造即丢弃；数字/日期类默认不自动应用），
    # 审查链路以 cleaned_text 优先。判定层不受影响（红线1：修复是输入净化，勾稽/阈值仍纯代码）。
    text_repair_enabled: bool = True
    # 正文重构（2026-10-22）：PDF 分栏/表格会把句子拆断、段落交错，纯代码合行修不了顺序。
    # 抽取前先让 LLM 还原段落顺序与断句（**不改字**，字符构成校验不过即回退原文），
    # 原始识别文本保留在 extracted_facts.original_text。涉密走合规端点（红线2）。
    text_restructure_enabled: bool = True
    # 重构触发：版式确被打散才调模型（短行占比与句末无标点占比同时超阈值；只数正文行，
    # 条款标题/字段标签/表格行不计）。正常排版的 PDF 不触发，省 30-90s。
    text_restructure_min_lines: int = 15
    text_restructure_short_ratio: float = 0.5
    text_restructure_noend_ratio: float = 0.5
    # 重构校验（字符构成差异上限）：整篇超限时按段落对齐，只回退超限的段、其余段采用重构结果。
    text_restructure_max_diff: float = 0.005
    # 模型去掉的「重复页眉页脚」（原文多次出现、别处已保留）最多占原文字数的比例；超过则视为截断/漏写，
    # 不按去重处理、把这些行插回原文。
    text_restructure_max_dedupe_share: float = 0.1

    # PDF 版面解析（扫描页/表格/印章/行片段）。阈值均按版面几何判定，不看页面总字数。
    # 扫描页：图片覆盖页面面积占比 >= coverage 且正文区（去掉上下页眉页脚带）字符密度（字/pt²）< density。
    # 页眉页脚/水印不会让扫描页漏 OCR；A4 页面 density=0.0002 约 100 字。
    pdf_scan_image_coverage: float = 0.5
    pdf_scan_text_density: float = 0.0002
    pdf_scan_margin_ratio: float = 0.08            # 页眉页脚带占页高比例（该带内文字不计入正文密度）
    # 跨页表格合并：上表须贴页底、下表须贴页顶（占页高比例内），相邻页，且列数一致/列边界近似对齐（pt）。
    pdf_table_edge_ratio: float = 0.15
    pdf_table_col_tolerance: float = 12.0
    # 无线/三线表：默认带线策略找不到表时，对「多行多列对齐」的页用文本策略重试一次。
    pdf_table_text_strategy: bool = True
    # 印章碎字：按字符几何识别圆周排列的单字（圆拟合残差/弧度/最少字数），合并为一条印章标注。
    pdf_seal_min_chars: int = 6
    pdf_seal_max_radius_cv: float = 0.2
    pdf_seal_min_arc_degrees: float = 120.0
    # 同一行被拆成多个片段（字间距很大的「甲 方」「年 月 日」）时按行合并：片段间距 <= factor × 字号，
    # 且至少一侧片段不超过 max_chars 字。
    pdf_row_merge_gap_factor: float = 1.6
    pdf_row_merge_max_chars: int = 2
    # 文本层兜底（无几何信息的来源，如扫描件 OCR 文本）：连续 N 行每行不超过 M 字才按印章碎字合并。
    seal_fallback_min_run: int = 5
    seal_fallback_max_chars: int = 1
    # 上传并发：语义闸与合同类型建议和要素抽取并行的线程数（1=串行）。DB 写回始终在主线程。
    upload_parallel_workers: int = 3
    # 功能可见性开关（三档，管理员在「系统设置」改、保存即生效）：all=全员 / staff=仅内部岗 / off=关闭。
    # 只控制业务功能入口与对应接口，**永不触碰红线机制**（脱敏/分级路由/grounding/确定性执行器/审计）——
    # 白名单与守护见 `api/features.py`、`tests/test_features.py`。默认 all，保持既有行为。
    # 起草功能尚未成熟：默认只对内部岗（管理员/法务/财务）可见，业务岗导航里不出现。
    # 要全员开放或彻底关闭，在「系统设置 · 功能可见性」改，不必改代码。
    feature_draft: Literal["all", "staff", "off"] = "staff"
    feature_compare: Literal["all", "staff", "off"] = "all"
    feature_key_info: Literal["all", "staff", "off"] = "all"
    feature_revision: Literal["all", "staff", "off"] = "all"
    feature_copilot: Literal["all", "staff", "off"] = "all"
    feature_attachments: Literal["all", "staff", "off"] = "all"
    # 附件核对的边界（防止 800 页附件把解析拖到超时）：每份合同最多几个附件、单个文件大小上限、
    # 只解析前 N 页（结算单/价格清单通常几页）、扫描件只 OCR 前 N 页、Excel 每个工作表只读前 N 行。
    attachment_max_files: int = 10
    attachment_max_mb: int = 30
    attachment_max_pages: int = 30
    attachment_ocr_max_pages: int = 10
    attachment_max_rows: int = 2000
    # 观测性（P1.5）：可选 Sentry 错误追踪（装 sentry_sdk + 配 DSN 即启用；不装不报错）。
    sentry_dsn: str | None = None
    # 多模态合同理解（P3.4）：扫描件版式/印章/表格结构的 VLM 理解。默认 off（无 VLM 端点时
    # 沿用 RapidOCR 文字识别）。开启后按敏感度路由（涉密走本地 VLM 端点，红线2）；输出仅作
    # 顾问信息标注"待核对"，不直接喂确定性执行器（红线1）。
    multimodal_enabled: bool = False
    # 主体真实性核验（顾问层，天眼查工商信息）。默认 off。查询词只含公司名/信用代码（公开工商
    # 信息，不含合同正文，红线2 守得住）；核验结果只展示、不参与确定性判定、不影响 gate（红线1）。
    # 核验失败/未配 token → 如实标注降级，绝不阻断审查、绝不编造。
    company_verify_enabled: bool = False
    tianyancha_token: str = ""               # 天眼查开放平台 token（空=未配置 → 启用也如实降级）
    # 统一登录（本组织用户中心）。本服务**不自己实现 SSO**：用户中心持有企微/友空间凭证、
    # 算准入名单、签 HMAC token，这边只验签。见 app/core/user_center.py。
    #   user_center_base            用户中心根地址，如 http://127.0.0.1:8090/user-center
    #   user_center_app_key         用户中心「系统管理」里登记的 app_key，决定 apps claim 认哪个
    #   user_center_session_secret  与用户中心 WECOM_SESSION_SECRET **完全一致**；
    #                               **空串 = 统一登录未配置**，/integration/exchange 诚实回 503
    # Standalone deployments use the provider-neutral v1 API. Legacy SSO/form pulls are opt-in.
    legacy_upstream_adapter_enabled: bool = False
    user_center_base: str = ""
    user_center_app_key: str = "contract-review"
    user_center_session_secret: str = ""
    #   user_center_service_token   本服务向用户中心自取用友 access_token / AI 网关 key 的密钥
    #                               （X-Service-Token）；登记在用户中心 sso_app.service_token。
    #                               **一把通用**，别按用途拆 —— 用户中心认的就是这一个字段。
    #                               空 = 未配置，用到它的接口诚实回 503。
    user_center_service_token: str = ""
    deepseek_user_id_hmac_secret: str = ""

    # AI 网关（LiteLLM）没有独立配置项：网关就是某一档 provider 的 base_url + model
    # （管理员在 /settings 里配，落 provider_override 表），额度按人算所以那一档勾
    # 「经 AI 网关取 key」，key 向用户中心要（见 app/core/llm_key.py）。
    # 曾经有个 llm_gateway_base，从加进来到删掉一直零引用 —— 网关地址只该有一处真相。
    # master key 全公司只有用户中心持有一份，本服务碰不到也不该碰。

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, v: str) -> str:
        """归一化为 psycopg 驱动。

        Neon / 多数托管 Postgres 给的连接串是 ``postgresql://``（或 ``postgres://``），
        本项目用 psycopg3，须是 ``postgresql+psycopg://``。这里自动改写，保留其余部分
        （含 ``?sslmode=require`` 等查询参数），避免「部署时手改 scheme」的踩坑。
        """
        if v.startswith("postgresql+"):
            return v
        if v.startswith("postgresql://"):
            return "postgresql+psycopg://" + v[len("postgresql://"):]
        if v.startswith("postgres://"):
            return "postgresql+psycopg://" + v[len("postgres://"):]
        return v


@lru_cache
def _env_settings() -> Settings:
    """环境变量 / .env 那一层。**它永远是默认值**，界面上的覆盖叠在它之上。"""
    return Settings()


_derived: Settings | None = None
_derived_key: tuple | None = None


def invalidate_overlay() -> None:
    """界面上的开关改了 → 丢掉派生值，下一次 ``get_settings()`` 重新叠。"""
    global _derived, _derived_key
    _derived, _derived_key = None, None


def get_settings() -> Settings:
    """当前生效配置 = 环境变量 + ``app_setting`` 表里的运行时开关覆盖。

    provider 三档不在这里叠（它们按档解析、还要按人取网关 key，见 ``llm/provider_store``）。
    这里只叠全局开关（agent_mode / 法宝 / OCR / 对抗复核…，名单见 ``core/app_settings``）；
    ``COMPLIANT_TIER`` 刻意不可覆盖 —— 涉密发去哪一档是红线2 的信任锚。

    派生对象按"覆盖内容"缓存，所以热路径上（每次 LLM 调用、每条规则都会问一次配置）不会
    每次都 copy 一遍模型；没有任何覆盖时直接返回环境变量那个对象，行为与从前完全一致。
    """
    from app.core.app_settings import active

    ov = active()
    if not ov:
        return _env_settings()
    key = tuple(sorted(ov.items()))
    global _derived, _derived_key
    if _derived is None or key != _derived_key:
        _derived, _derived_key = _env_settings().model_copy(update=dict(key)), key
    return _derived


def _clear_settings_cache() -> None:
    """兼容既有 34 处 ``get_settings.cache_clear()``（测试改 env 后重建配置）。"""
    _env_settings.cache_clear()
    invalidate_overlay()


get_settings.cache_clear = _clear_settings_cache  # type: ignore[attr-defined]
