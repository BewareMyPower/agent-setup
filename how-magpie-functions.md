核心原理是：**Magpie 是 Pi 与 Devin 之间的协议适配器和凭证路由层**，并不是让 Pi 直接启动 Devin CLI。

## 整体流程

```text
Pi
  ↓ OpenAI-compatible 请求
Magpie 本地网关：http://127.0.0.1:3425
  ↓ 模型发现、路由、凭证和协议转换
Devin Plugin / Devin API
  ↓ 流式回复、工具调用、推理
Magpie
  ↓ 转成 Pi 能理解的格式
Pi
```

## 1. 模型发现

Magpie 运行以下命令读取 Devin 模型：

```bash
devin models list --format json
```

返回的不是普通单模型列表，而包含：

- 模型家族：`SWE-2`
- 家族 ID：`swe-2`
- 具体变体：`swe-2-medium`、`swe-2-high`、`swe-2-max`
- 上下文长度和最大输出长度
- 是否支持图片
- 推理档位

Magpie 将这些内容整理成统一目录，例如：

```text
devin/swe-2
devin/swe-2-medium-lightning
devin/claude-opus-5-5
```

其中，`devin/swe-2` 是家族入口；Pi 选择的推理档位由 Magpie 映射成具体变体。

相关实现主要位于：

- `internal/provider/devin.go`
- `internal/provider/devin_accounts.go`
- `internal/agent/agents.go`

## 2. 写入 Pi 配置

执行：

```bash
magpie pi devin/swe-2
```

会让 Magpie 在 Pi 中写入：

- `~/.pi/agent/models.json`
- `~/.pi/agent/settings.json`

其中 `models.json` 注册一个名为 `magpie` 的 provider：

```json
{
  "providers": {
    "magpie": {
      "api": "openai-completions",
      "apiKey": "magpie",
      "baseUrl": "http://127.0.0.1:3425/v1",
      "models": []
    }
  }
}
```

`apiKey: "magpie"` 不是 Devin 密钥，只是 Magpie 网关用来识别和统计这个调用来源的本地 key。

同时，Magpie 为每个模型补充：

- `contextWindow`
- `maxTokens`
- `reasoning`
- `thinkingLevelMap`
- 图片输入能力
- 每个模型对应的原始协议

## 3. Pi 发起请求

Pi 选择 `magpie/devin/swe-2` 后，请求类似：

```http
POST http://127.0.0.1:3425/v1/chat/completions
Authorization: Bearer magpie
```

请求体中的模型是：

```json
{
  "model": "devin/swe-2"
}
```

因此，Pi 不需要知道 Devin 的认证信息、内部 API 地址或工具协议。

## 4. Magpie 调用 Devin

在迁移到 Devin 社区插件之后，Magpie 的插件所有权负责：

- 管理 Devin 登录
- 刷新和列出模型
- 发起 Devin 请求
- 解码流式回复
- 记录 usage 和失败状态
- 支持多个 Devin 账号和路由故障切换

迁移前的内置实现位于 `internal/gateway/devin.go`，会调用 Devin 的 Windsurf Connect RPC：

```text
/exa.api_server_pb.ApiServerService/GetChatMessage
```

它使用的不是普通 OpenAI 格式，而是 Devin 自己的 Protobuf 和流式 Connect 协议。

Magpie 负责：

- 将 OpenAI Chat/Responses/Messages 请求转换成 Devin 的内部请求
- 将 Pi 的工具定义传给 Devin
- 将推理档位转换成具体的 Devin 模型变体
- 解码 Devin 的流式事件
- 再转换成 Pi 的流式回复格式
- 翻译工具调用、图片、用量和错误状态

## 为什么需要 Magpie

没有 Magpie 时，Pi 只能直接调用符合以下协议之一的外部服务：

- OpenAI Chat Completions
- OpenAI Responses
- Anthropic Messages
- Google Gemini

目前 Devin CLI 的主要调用方式不是这些协议，而是自己的 CLI、登录状态和 Connect/Protobuf 接口。

所以 Magpie 相当于两层功能：

```text
协议网关 + 账号/模型管理器
```

简化理解：

```text
Pi 只看到一个兼容服务
Magpie 负责把它转换成 Devin 能处理的请求
Devin 负责模型推理
Magpie 再把结果翻译回 Pi
```

因此，`models pi` 只是预览可选模型；`magpie pi devin/swe-2` 才会真正写入 Pi 的 `models.json` 和默认模型配置。

## 新增模型与定价

Devin 上游新增模型后，Magpie 能读到它，但默认不向 Pi 暴露；计划内的模型上游上报的价格是 0，Pi 的费用显示也会是 0。新机器上按下面四步补齐。

### 1. 暴露模型

```bash
magpie provider models devin            # 末尾的 not shown 列出未暴露的模型
magpie provider models devin +swe-2-1   # 暴露一个，其余变体同理
```

### 2. 记录价格

`magpie model price` 的单位是 USD / 1M tokens，四个值依次是输入、输出、cache read、cache write；0 表示该部分不收费。

```bash
magpie model price devin/swe-2-1 2,10,0.2,0
magpie model prices                      # 列出手动记录的价格
```

### 3. 写入 Pi 的 models.json

模型列表变化时 Magpie 会重写 `~/.pi/agent/models.json`。计划内模型的价格通常不会跟着写进去，需要手动补 `cost`：

```json
"cost": { "input": 2, "output": 10, "cacheRead": 0.2, "cacheWrite": 0 }
```

该字段用于 Pi 的费用显示和 `pi.cost.total` 指标。Pi 打开 `/model` 时会重新读取该文件，不需要重启。

### 4. 核对

```bash
magpie models | grep swe-2-1
magpie model price devin/swe-2-1
```

注意两点：

- `magpie model price` 的记录在 Magpie 侧；`models.json` 是生成的副本。模型列表再次变化后如果 `cost` 又回到 0，需要重新补一次。
- 列表价和促销价会变。例如 SWE-2.1 在 2026-12-08 前对 self-serve 免费，2026-12-09 到 2027-01-30 是 $0.50/$2.50/$0.05，之后是 $2/$10/$0.20。记录哪个口径自行决定，上面的例子用列表价。
