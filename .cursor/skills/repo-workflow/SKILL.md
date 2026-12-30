---
name: repo-workflow
description: "本仓库做任何任务前先执行、做完后审查的统一工作流。做任务前：复述目标、选 playbook、先定数据形状、套用原则。做完后：interrogate 对抗审查、no-comments 注释审查、prove it works 真实验证。"
disable-model-invocation: true
---

# 仓库工作流（pstack 套用）

本仓库的所有任务统一按此工作流执行。pstack 已装入 `pstack/`（60 技能、2 agent、22 playbook）。本技能是套用入口，细节读取 `pstack/skills/<name>/SKILL.md`。

## 做任务前（执行）

1. **复述目标**。用一句话重述用户目标和能满足它的最小改动，再动手。首条子代理简报、PR `## Why`、最终报告都以目标开头。
2. **选 playbook**。按任务类型匹配 `pstack/skills/poteto-mode/playbooks/<title>.md`，把步骤列入待办。类型：investigation / bug-fix / feature / refactoring / perf-issue / hillclimb / prototype / autonomous-run 等。大范围或无匹配的走 `pstack/skills/figure-it-out/SKILL.md`。
3. **先定数据形状**。写代码前先命名核心数据结构与类型。跨函数边界先读 `pstack/skills/architect/SKILL.md` 定调用方用法、类型、模块形状。需要并发/多方案对比先读 `swarm` / `arena`。
4. **套用原则**。读取并应用相关 `pstack/skills/principle-*/SKILL.md`，每条决策点明所用原则及它改变的具体选择。核心：
   - 懒惰协议：最小改动，能删则删，不加无谓抽象。
   - 根本原因：修根因不修症状，守卫只在状态合法时才算修复。
   - 可验证单元：拆成每步带检查的小单元，验证后再推进。
   - 减法优先：先删死重再构建。
   - 领域建模：有状态/多分支逻辑用结构（状态机、注册表、reducer）而非散落条件。

## 做完后（审查）

1. **interrogate 对抗审查**。读 `pstack/skills/interrogate/SKILL.md`。尝试打破本次改动，每个发现必须用真实运行证明（失败测试、复现脚本、命令输出），只保留被运行验证的发现。无发现也是合法结果。不改代码，只报告。
2. **no-comments 注释审查**。读 `pstack/skills/no-comments/SKILL.md`。审查新增注释，删除冗余、重复、显而易见的注释，只保留无法用代码表达的约束。
3. **prove it works 真实验证**。读 `pstack/skills/principle-prove-it-works/SKILL.md`。对照真实产物验证，不是「能编译」就算过，而是跑出实际输出证明行为正确。能自己跑的检查绝不交给人。

## 环境约束（Arena Agent Mode）

本环境非 Cursor 本体。pstack 依赖 Cursor `Task` 子代理和特定模型 slug 的部分（多模型面板、`/deslop`、`control-ui`）无法原样调用。替代做法：
- 审查时以对抗视角自行逐项验证，必要时用并行分析覆盖多角度。
- 子代理工作由主线程承担，保持上下文窗口整洁，重活路由到独立分析。
- 原则与 playbook 的语义照常套用，不因工具缺失而降低标准。

## 不变量

- 可逆工作直接做，不问；不可逆写（force-push 共享分支、部署、删数据）必须暂停。
- 每个声明都给证据或标注（实测 / 推断 / 猜测）。
- 简洁陈述句，不堆砌。先讲对用户改变了什么。
