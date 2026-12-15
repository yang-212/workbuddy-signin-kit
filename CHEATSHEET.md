# WorkBuddy 自动签到 · 本机自动化速查

> 适用对象：已按 [README.md](README.md) 完成部署的用户。日常维护只需本文，无需看代码。
>
> 下文路径以 `%USERPROFILE%\workbuddy-auto-signin`（默认安装位置）为例，装在别的目录就换成你的实际路径。

## 这套本机自动化由什么组成

| 计划任务 | 默认时间 | 干什么 |
|---------|---------|--------|
| `WorkBuddyAutoSignin` | 每天 09:30 | 主签到：签到 + 成长中心领能量 |
| `WorkBuddyGrowthPoll` | 01/05/09/13/17/21 点 | 轮询补签：先查状态，没签才签，漏哪班补哪班 |
| `WorkBuddyRefreshSecret` | 每天 14:30 | 凭据续期：把最新登录态同步到你的私有仓库 Secret，云端兜底永远用新凭据 |

三张卡（计划任务）全自动跑，不需要开机登录后手动做任何事。

## 方式一：对 WorkBuddy 说自然语言（推荐）

安装时自动装了维护 Skill，直接在对话里说：

- **「签到状态」** —— 查今天签到状态、连签天数、累积积分
- **「签到 doctor」** —— 全链路体检（凭据解密 / 网络 / 接口）
- **「重装签到」** —— 计划任务坏了或改了配置后一键重建
- **「签到日志」** / **「凭据续期」** / **「改签到班次」** —— 对应查日志 / 手动续期 / 调整班次

## 方式二：命令行速查（PowerShell）

```powershell
# 立即手动签一次（当天已签会返回 ALREADY，不会重复领）
python "$env:USERPROFILE\workbuddy-auto-signin\signin.py" auto

# 查当前状态
python "$env:USERPROFILE\workbuddy-auto-signin\signin.py" status

# 全链路体检
python "$env:USERPROFILE\workbuddy-auto-signin\signin.py" doctor

# 手动续期凭据（401 失效时第一时间跑这个）
python "$env:USERPROFILE\workbuddy-auto-signin\refresh-secret.py"

# 查看日志末尾（-Encoding UTF8 必带，否则中文乱码）
Get-Content "$env:USERPROFILE\workbuddy-auto-signin\signin.log" -Tail 20 -Encoding UTF8

# 查 3 个计划任务下次运行时间
Get-ScheduledTask -TaskName "WorkBuddy*" | Get-ScheduledTaskInfo
```

## 改配置

所有可变项集中在一个文件：`%USERPROFILE%\workbuddy-auto-signin\config.json`
（仓库地址 / Secret 名 / 签到时间 / 补签班次 / 续期时间）

改完重跑一次安装脚本即生效（幂等，会覆盖重建计划任务）：

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\workbuddy-auto-signin\setup-windows.ps1"
```

## 故障速查

| 现象 | 处理 |
|------|------|
| 收到红色失败卡 / 401 | 凭据失效：`python refresh-secret.py` 手动续期一次 |
| 本机连续几天没动静 | 对 WorkBuddy 说「签到 doctor」看全链路 |
| WorkBuddy 客户端升级后本机签到报错 | 已内置自动适配（自寻真正 Electron 本体）；仍报错就重跑 setup |
| 想看某班为什么延迟 | 飞书卡片正文「执行记录」行直接标了排队延迟 |

## 状态码含义

| 状态码 | 含义 | 卡片颜色 |
|--------|------|---------|
| SUCCESS / CLAIMED | 签到成功（CLAIMED 为补跑场景签上） | 🟢 绿 |
| ALREADY | 今天已签过，幂等跳过 | 🔵 蓝（巡检卡） |
| GROWTH | 成长中心领取完成 | 🟢 绿 |
| ERROR | 执行出错 | 🔴 红 |

> 绿卡 = 有新积分；蓝卡 = 流程正常但无新入账；红卡 = 出事要处理。
> 云端兜底班的卡片由 GitHub Actions 推送，本机班的签到结果可在日志里看。
