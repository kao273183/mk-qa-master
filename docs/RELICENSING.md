# MK QA Master v2.0: advance license notice

**The current license is still MIT.** This notice supersedes the earlier
[Apache 2.0 proposal](https://github.com/kao273183/mk-qa-master/blob/v1.5.0/docs/RELICENSING.md).
It does not apply new terms to this repository or publish a release.

## Proposed terms for v2.0

| Use | Proposed treatment |
| --- | --- |
| Personal, educational, and other noncommercial use | Free use |
| A company's own QA, including CI and testing products it develops or operates, even if those products are paid | Free internal use |
| Resale, paid distribution, bundling with a paid product, or paid hosting for customers | Prior written commercial permission |
| Using the software to provide paid QA services to customers | Prior written commercial permission |

Any fee and authorized scope would be agreed separately. Running this tool
does not by itself change the terms that apply to your own tests or reports.
Existing MIT grants and third-party licenses remain unaffected. The
[full draft terms](LICENSING-V2-DRAFT.md) are for review; they are not in effect.

## How the transition would work

- We plan to go directly to v2.0 instead of shipping v1.6 for the notice.
- For this transition only, the [policy](DEPRECATION-POLICY.md#license-changes)
  allows a public default-branch notice instead of a separate advance-notice
  minor release. Leave at least 14 calendar days after the corrected notice is
  merged into the public default branch. A draft pull request does not start
  this period. A material narrowing of the proposed permissions resets it.
- No date is set. Before activation, review the final terms, confirm the covered
  material and any third-party rights, and provide a licensing contact.
  The final license and effective release will be announced separately.
- Prior MIT releases remain available under their existing terms. The
  v1.x bug-fix policy of at least six months after v2.0 ships is unchanged.

## Stay on the MIT v1.x line

Use `pip install 'mk-qa-master>=1,<2'`. For MCP, keep your existing `env`
and change the launch command and arguments to:

```json
{
  "command": "uvx",
  "args": ["--from", "mk-qa-master>=1,<2", "mk-qa-master"]
}
```

For a specific existing release, use `uvx mk-qa-master@1.5.0`. A fresh or
re-resolved unpinned installation can pick a later major version when one
becomes available. See the [uv version selection guide](https://docs.astral.sh/uv/guides/tools/#requesting-specific-versions).

## 中文摘要

目前仍採 MIT。本預告取代先前的 Apache 2.0 方案。新版擬保留個人或公司內部 QA
免費使用；轉售、包入付費產品、對外收費代管或用於客戶收費 QA，擬需事先書面商用
授權。這次擬不發 1.6；預告進入公開預設分支後至少留 14 個日曆天。新條款尚未
生效，沒有發布日期；已依 MIT 取得的權利不變。
