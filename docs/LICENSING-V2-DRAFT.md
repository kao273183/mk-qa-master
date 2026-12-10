# MK QA Master v2.0 licensing proposal

> **Draft for review only. These proposed terms are not an offer of license and are not in effect.** The repository's current [MIT license](../LICENSE) and the licenses of previously released artifacts are unchanged. Do not merge or release this proposal as the final license.

## Policy in brief ｜ 授權方向

- **Free internal QA.** Individuals may use the proposed release for personal, educational and noncommercial work. Companies may use it without a fee for their own QA, including testing their own products and operating their own CI.
- **Prior written permission for external commercial use.** Resale, paid distribution, bundling with a product provided for payment, commercial hosting, and paid QA services for customers require a separate written commercial license. Approval and pricing, if any, are agreed separately.
- **No retroactive change.** Prior MIT releases remain under MIT. The proposed starting point is v2.0.0, subject to approval of the text and a review of rights.

公司可免費用於內部 QA，包括測試自家產品和在自家 CI 跑測試。若要轉售、付費散布、包進對外販售的產品、對外收費代管，或作為替客戶提供的收費 QA 服務，須另取得書面商業授權。已按 MIT 發出的版本不受影響。

## Candidate license text (not effective)

**Working title:** MK QA Master Community Use License  
**Licensor:** Jack Kao, to the extent he owns or is authorized to license the covered material.

1. **Covered software.** These terms apply only to versions and material expressly designated under them by the licensor. They do not replace third-party licenses or limit rights already granted under MIT or another license. Statutory rights are unaffected.
2. **Permitted use.** Subject to these terms, you may, without paying a license fee, install, run, copy and modify the covered software for personal, educational or other noncommercial use, or for your organization's own internal QA. Internal QA includes testing products your organization develops or operates, running tests in its own CI, and sharing copies or modifications within that organization for those purposes. It does not include providing the covered software or its functionality to customers as a commercial offering.
3. **External commercial use.** You must obtain a separate written commercial license from the licensor before reselling the covered software, distributing it for payment, bundling it into a product provided for payment, operating it as a paid or monetized hosted offering for third parties, or using it to provide paid QA services to customers. That agreement determines the permitted use, scope and any fees.
4. **Noncommercial redistribution (proposed, review required).** You may share unmodified or modified copies for noncommercial purposes under these same terms, provided you retain the applicable copyright and license notices and clearly identify your changes. This does not authorize external commercial use or imply endorsement. The final choice on public noncommercial forks must be approved before release.
5. **Your work and other rights.** Running your own tests with the software does not, by itself, put your test cases or reports under these terms. These terms do not grant rights to use the project's trademarks or override separately applicable terms for bundled third-party material.
6. **Warranty and liability.** To the extent permitted by applicable law, the covered software is provided as is, without warranty, and the licensor is not liable for damages arising from use of the covered software.

## Examples for review

| Scenario | Proposed treatment |
| --- | --- |
| Company runs the tool in CI against its own web or mobile product, whether or not that product is paid | Free internal QA |
| Consultancy uses the tool as part of paid testing for a client | Prior written commercial license |
| Vendor bundles the tool in a paid product, resells it, or offers it to customers through a paid hosted service | Prior written commercial license |
| Hobbyist runs or modifies it for a personal learning project | Free use |
| Public hobby fork shared at no charge and for noncommercial use | Permitted under the candidate text, pending explicit approval of section 4 |
| Team continues using the previously published MIT 1.5.0 distribution | Existing MIT terms |

## Before activating these terms

- [ ] Verify rights and provenance for files included in v2.0. Review external contributions, bundled material and copied files. Retain applicable notices and existing grants; remove or replace code that cannot be included on the intended terms where necessary.
- [ ] Review the final text and the boundary for public noncommercial redistribution, customer-facing QA, paid bundles and hosting. Approve a commercial licensing contact and the scope of the separate agreement.
- [ ] Confirm v2.0.0 as the effective release. Replace the English license and revise the Traditional Chinese translation only in the activation change; retain the original MIT text and notices where applicable.
- [ ] Supersede the Apache 2.0 announcement in the English README and [previous relicensing plan](RELICENSING.md). Update both README badges, migration notes and applicable release policy without retroactively changing prior versions.
- [ ] Synchronize the license file, Python build metadata, and Claude/Codex plugin manifests. Inspect the built wheel and sdist for the correct license text and metadata; do not label the new terms as MIT, Apache, or OSI-approved.
- [ ] Publish only after review and explicit approval. Do not retag an existing release or alter previously published PyPI artifacts.

This PR deliberately adds only this review document. It does not change the effective license, package metadata, version, product functionality, or release workflow.
