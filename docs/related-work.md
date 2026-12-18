# Related research and industry practice

GovernedGraph applies the following published ideas; they inform the design and are not validation of it.

| Principle | Source | How GovernedGraph applies it | Where GovernedGraph differs |
|---|---|---|---|
| Baseline bootstrapping | [1], [2] | Strategies with thin evidence keep their place; only well-evidenced strategies reorder. | Governs approved strategies per context rather than solving batch RL over an MDP; uses a hard minimum-sample cut like SPIBB, not Soft-SPIBB's graded constraint; claims no SPI guarantee. |
| High-confidence improvement | [3] | A strategy passes another only when P(better) reaches the board's swap confidence. | Uses a pairwise Beta-posterior test on observed FCR, not an off-policy estimate of a whole ranking. |
| Conservative floor against a baseline | [4] | Every uplift check tests treatment against a board-set share of control, and a confident breach reverts to the static expert ranking. | CLUCB-style behavior stays conservative at every step, while GovernedGraph detects a breach and reverts; repeated checks use a strict z, not a formal anytime-valid bound. |
| Fixed control group; optimisation is not experimentation | [8], [9] | The 5% control arm on the static expert ranking never changes; learning is reported as optimisation; no causal uplift is claimed. | Reorders approved strategies under governance tiers rather than shifting traffic between variants. |
| Verify numbers outside the model and fail closed | [5] | Member figures enter only through placeholders bound by code, and any untraceable figure, in digits or words, blocks the answer. | Proof-Carrying Numbers marks unverified numbers; GovernedGraph blocks the answer and never lets the model write a member figure. |
| Symbolic references to source fields | [6] | The model writes `{{value:id}}` and `{{asof:id}}`; code binds them, and a deterministic evaluator checks that each reference fits its claim. | SymGen lets the model derive new values from references; GovernedGraph forbids any model-derived value (B2). |
| Fairness without sensitive data in the runtime | [7] | Demographics stay in the segregated cohort zone for aggregate audit and veto, and runtime-segment warnings watch channel and accessibility mode. | A warning triggers a cohort audit, never a suspension; there is no shared knowledge platform. |

## References

1. R. Laroche, P. Trichelair, R. Tachet des Combes. Safe Policy Improvement with Baseline Bootstrapping. ICML 2019. https://arxiv.org/abs/1712.06924
2. K. Nadjahi, R. Laroche, R. Tachet des Combes. Safe Policy Improvement with Soft Baseline Bootstrapping. ECML-PKDD 2019. https://arxiv.org/abs/1907.05079
3. P. S. Thomas, G. Theocharous, M. Ghavamzadeh. High Confidence Policy Improvement. ICML 2015, PMLR 37:2380-2388. https://proceedings.mlr.press/v37/thomas15.html
4. A. Kazerouni, M. Ghavamzadeh, Y. Abbasi-Yadkori, B. Van Roy. Conservative Contextual Linear Bandits. NeurIPS 2017. https://proceedings.neurips.cc/paper_files/paper/2017/file/bdc4626aa1d1df8e14d80d345b2a442d-Paper.pdf
5. A. V. Solatorio. Proof-Carrying Numbers (PCN): A Protocol for Trustworthy Numeric Answers from LLMs via Claim Verification. arXiv:2509.06902, 2025. https://arxiv.org/abs/2509.06902
6. L. Torroba Hennigen, S. Shen, A. Nrusimha, B. Gapp, D. Sontag, Y. Kim. Towards Verifiable Text Generation with Symbolic References. arXiv:2311.09188, 2023. https://arxiv.org/abs/2311.09188
7. M. Veale, R. Binns. Fairer machine learning in the real world: Mitigating discrimination without collecting sensitive data. Big Data & Society 4(2), 2017. DOI 10.1177/2053951717743530. https://ora.ox.ac.uk/objects/uuid:91cb5f96-4a35-4807-8736-16a035aa6784
8. Braze documentation: Optimize with BrazeAI (formerly Intelligent Selection). https://www.braze.com/docs/user_guide/brazeai/intelligence_suite/variant_selection
9. Optimizely documentation: Maximize lift with multi-armed bandit optimizations. https://docs.optimizely.com/experimentation-strategy/docs/maximize-lift-with-multi-armed-bandit-optimizations
