# MK QA Master v1.6.0: advance license notice

**v1.6.0 remains MIT.** This advance notice supersedes the earlier
[Apache 2.0 proposal](https://github.com/kao273183/mk-qa-master/blob/v1.5.0/docs/RELICENSING.md).
It is not a new license or an announcement that new terms are in effect.

## What we are proposing for v2.0

| Use | Proposed treatment |
| --- | --- |
| Personal, educational, and noncommercial use | Free use |
| A company's own QA, including its own CI and testing its own paid products | Free internal use |
| Paid resale, distribution or bundling of the tool; paid hosting for customers | Obtain prior written commercial permission |
| Using the tool to provide paid QA services to customers | Obtain prior written commercial permission |

A commercial agreement would set its scope and any fee. Using this tool
does not by itself change the terms that apply to your own tests or reports.
Final text, effective release, and commercial contact will be announced
separately. This proposal does not change the rights you have already received
under MIT, or replace other applicable licenses or notices.

## Stay on the MIT v1.x line

For a Python installation:

```sh
pip install 'mk-qa-master>=1,<2'
```

If you launch through MCP, change only the command and arguments and keep your
existing environment settings:

```json
{
  "command": "uvx",
  "args": ["--from", "mk-qa-master>=1,<2", "mk-qa-master"]
}
```

For a repeatable install of a particular prior release, you can also run
`uvx mk-qa-master@1.5.0`. Don't rely on an unpinned command: a fresh or
re-resolved install can pick a later major version when one is available.
See [uv's version selection guide](https://docs.astral.sh/uv/guides/tools/#requesting-specific-versions).

The existing [release policy](DEPRECATION-POLICY.md) continues to apply,
including at least six months of v1.x bug-fix maintenance after v2.0 ships.

## 中文摘要

v1.6.0 仍採 MIT。本預告取代先前「2.0 將改採 Apache 2.0」的規劃，
不代表新條款已生效。新版擬保留個人及公司內部 QA 免費使用；轉售、包入付費
產品、向客戶收費代管，或用本工具提供收費 QA 服務，將須先取得書面商用授權。
已依 MIT 取得的版本與權利不變；以上安裝設定可保留在 MIT v1.x。
