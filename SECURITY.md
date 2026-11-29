# Security Policy

## 项目安全边界

视频知识库是一个**本地单机应用**：所有数据（数据库、视频、API Key、登录态）都保存在你自己的电脑上，不经过任何第三方服务器（AI 问答/转写除外——仅当你主动配置云服务时，相关内容会发送给你配置的服务商）。

## 报告漏洞

如果你发现了安全漏洞（例如：路径穿越、密钥泄露、命令注入、越权访问），请**不要**直接开公开 issue，而是通过 GitHub 的 [Private Vulnerability Reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability) 私下报告，或发送邮件至仓库 README 中的联系方式。

我会在 **72 小时内**响应，并与你协调修复与披露时间。

## 支持范围

| 版本 | 支持 |
|---|---|
| 最新发行版 | ✅ 安全修复 |
| 旧版本 | ❌ 请升级到最新版 |

## 已知安全设计

- API Key / Cookie 本地加密存储（Fernet，密钥文件 `data/secret.key` 不入版本库）
- 演示模式不写磁盘、不发起真实采集
- 所有文件导出路径经目录穿越校验
- MCP 连接令牌与危险操作确认令牌分离
