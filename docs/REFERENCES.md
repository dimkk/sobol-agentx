# Public References

References are split strictly between sources used during AgentX's initial design and contemporary post-design comparisons that did not influence AgentX's initial design.

## Historical Design References (Used During Initial Design)

### Protocol & Engineering Standards

- [MCP Server Tools (`2025-06-18`)](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) and [MCP Lifecycle (`2025-06-18`)](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle) define native tool discovery, invocation, annotations, and lifecycle primitives.
- [MCP Server Instructions](https://blog.modelcontextprotocol.io/posts/2025-11-03-using-server-instructions/), [MCP specification repository](https://github.com/modelcontextprotocol/modelcontextprotocol), and [MCP announcement](https://www.anthropic.com/news/model-context-protocol) document server-level guidance and protocol evolution.
- [Agent Skills (`SKILL.md`)](https://github.com/agentskills/agentskills) and [Skills over MCP overview](https://modelcontextprotocol.io/extensions/skills/overview) define three-stage progressive disclosure for procedural skills.
- [JSON Schema Draft 2020-12](https://json-schema.org/draft/2020-12) defines strict closed-object schema validation used across AgentX contract schemas.
- [OpenAPI Specification 3.1.1](https://spec.openapis.org/oas/v3.1.1.html) and [Arazzo Specification](https://github.com/OAI/Arazzo-Specification) define declarative HTTP API and workflow descriptions.
- [GraphQL Specification (October 2021)](https://spec.graphql.org/October2021/) and [Apollo MCP Server](https://github.com/apollographql/apollo-mcp-server) inform typed schema introspection and bounded GraphQL-to-MCP adaptation.
- [RFC 9457, Problem Details for HTTP APIs](https://www.rfc-editor.org/rfc/rfc9457.html), [RFC 6901, JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901.html), and [RFC 6902, JSON Patch](https://www.rfc-editor.org/rfc/rfc6902.html) define structured problem details, field paths, and bounded patch operations.

### Empirical Agent, Tooling & MCP Research

- Yang et al. (2024), [SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering](https://arxiv.org/abs/2405.15793) (NeurIPS 2024).
- Patil et al. (2024), [Gorilla: Large Language Model Connected with Massive APIs](https://doi.org/10.52202/079017-4020) (NeurIPS 2024).
- Li et al. (2023), [API-Bank: A Comprehensive Benchmark for Tool-Augmented LLMs](https://aclanthology.org/2023.emnlp-main.187/) (EMNLP 2023).
- Shinn et al. (2023), [Reflexion: language agents with verbal reinforcement learning](https://doi.org/10.52202/075280-0377) (NeurIPS 2023).
- Wang et al. (2025), [MCP-Bench: Benchmarking Tool-Using LLM Agents with Complex Real-World Tasks via MCP Servers](https://arxiv.org/abs/2508.20453).
- Mo et al. (2025), [LiveMCPBench: Can Agents Navigate an Ocean of MCP Tools?](https://arxiv.org/abs/2508.01780).
- Hasan et al. (2026), [Model Context Protocol (MCP) Tool Descriptions Are Smelly!](https://arxiv.org/abs/2602.14878).
- Paschalides et al. (2026), [MCP-GRANITE Benchmark: GRANularity Interface TEsting for MCP-Based LLM Agents](https://arxiv.org/abs/2609.24161) (MASCOTS 2026).
- Wang et al. (2026), [Action Boundary Blindness: When LLM Agents Cannot Tell Where One Action Ends and Another Begins](https://aclanthology.org/2026.acl-long.1711/) (ACL 2026).
- Zhang et al. (2026), [Report: Progressive Disclosure of Agent Skills](https://arxiv.org/abs/2609.35692).
- Nakasuji (2026), [Skill Blocks: How Should an Agent Load Its Skill?](https://arxiv.org/abs/2608.14943).
- Vachtsevanou et al. (2023), [Signifiers as a First-class Abstraction in Hypermedia Multi-Agent Systems](https://arxiv.org/abs/2302.06970) (AAMAS 2023).
- Tran (2026), [Where the Tokens Go: A Measured Anatomy of LLM Agent Trajectory Costs](https://aclanthology.org/2026.realm-1.24/) (REALM 2026 Workshop).
- Cemri et al. (2025), [Why Do Multi-Agent LLM Systems Fail?](https://arxiv.org/abs/2503.13657) (MAST).
- Hasan et al. (2026), [Livelock in the Agent Harness: Delegation-Induced Liveness Failure in LLM Systems](https://arxiv.org/abs/2612.09306).
- Su et al. (2026), [Failure makes the agent stronger: Enhancing Accuracy through Structured Reflection for Reliable Tool Interactions](https://aclanthology.org/2026.findings-acl.618/) (Findings of ACL 2026).
- Yu, Shen & Chen (2026), [PRFC: Learning Progressive Recovery from Function Calling Errors for Tool-Using LLMs](https://aclanthology.org/2026.findings-emnlp.1762/) (Findings of EMNLP 2026).
- Zhang & Choi (2025), [Clarify When Necessary: Resolving Ambiguity Through Interaction with LMs](https://aclanthology.org/2025.findings-naacl.306/) (Findings of NAACL 2025).
- Ong et al. (2025), [RouteLLM: Learning to Route LLMs with Preference Data](https://arxiv.org/abs/2406.18665) (ICLR 2025) — negative design decision keeping model routers out of `sobol-agentx`.

### Industry Field Reports & Terminology

- Microsoft Developer Blog (2026), [Don't rewrite your CLI for agents](https://developer.microsoft.com/blog/dont-rewrite-your-cli-for-agents/).
- Paktiti / WorkOS (2026), [Agent experience: How to design products that agents can actually use](https://workos.com/blog/agent-experience-oujuh).
- Mastykarz / Microsoft Developer Blog (2026), [Not all model upgrades are upgrades](https://developer.microsoft.com/blog/not-all-model-upgrades-are-upgrades/).
- Anthropic (2025), [Writing effective tools for agents — with agents](https://www.anthropic.com/research/writing-tools-for-agents) and [Code execution with MCP](https://www.anthropic.com/research/code-execution-with-mcp).
- Biilmann (2025), [Introducing AX: Why Agent Experience Matters](https://biilmann.blog/articles/introducing-ax/) (terminology background).

### Value, Scenarios, Usability & Interactive Inspection

- Boehm (2003), [Value-based software engineering](https://doi.org/10.1145/638750.638776) (ACM SIGSOFT SEN 28(2)).
- Christensen et al. (2016), [Know Your Customers' "Jobs to Be Done"](https://hbr.org/2016/09/know-your-customers-jobs-to-be-done) (Harvard Business Review).
- Kazman et al. (1998), [The Architecture Tradeoff Analysis Method (ATAM)](https://www.sei.cmu.edu/documents/1186/1998_005_001_16646.pdf) (CMU/SEI-98-TR-008).
- Norman (2008), [Signifiers, not affordances](https://jnd.org/signifiers-not-affordances/); Nielsen (1994), [10 Usability Heuristics for User Interface Design](https://www.nngroup.com/articles/ten-usability-heuristics/); Nielsen (2006), [Progressive Disclosure](https://www.nngroup.com/articles/progressive-disclosure/).
- Rodden, Hutchinson & Fu (2010), [Measuring the User Experience on a Large Scale (HEART)](https://doi.org/10.1145/1753326.1753687) (CHI 2010).
- [Swagger UI](https://swagger.io/tools/swagger-ui/) and [Storybook stories](https://storybook.js.org/docs/writing-stories) inform interactive contract inspection and named state examples in AgentX Explorer.
- Complementary open-source tools (reused rather than rebuilt): [Inspect AI](https://github.com/UKGovernmentBEIS/inspect_ai), [Promptfoo](https://github.com/promptfoo/promptfoo), [AgentReady](https://github.com/agentready-org/standard), and [AGENTS.md](https://github.com/agentsmd/agents.md).

## Contemporary / Post-Design Comparison References (Not Historical Design Precursors)

The following Spotify Backstage (2022–2026) references were **not** used during AgentX's initial design; they are included strictly as a post-design contemporary boundary comparison and independent source of architectural observations (including `AiResource`, `API type: mcp-server`, MCP Actions Registry with OAuth CIMD, `/llms.txt`, and `@backstage/cli-module-ai` with its unverified-ownership security caveat):

- [Backstage repository](https://github.com/backstage/backstage) and [What is Backstage?](https://backstage.io/docs/next/overview/what-is-backstage/) document the organizational developer portal and Software Catalog architecture (verified `2026-12-19`).
- [Backstage AI overview](https://backstage.io/docs/ai/) and [AI in the Catalog](https://backstage.io/docs/ai/ai-in-the-catalog/) document `AiResource`, `API type: mcp-server`, MCP Actions, `/llms.txt`, and CLI skill resolution (verified `2026-12-19`).
- [BackstageCon & KubeCon NA 2026 highlights](https://backstage.io/blog/2026/12/01/backstagecon-kubecon-na-26-salt-lake-city/) summarizes Backstage 2026 ecosystem priorities and AI workflow integration (verified `2026-12-19`).
