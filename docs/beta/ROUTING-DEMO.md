# Route tasks against a mixed catalog

CapWiki searches descriptions of the skills available to an agent and returns a short list. It does not return the full instructions in that discovery response. A separate read loads the chosen skill.

This demo puts **36 synthetic skills in one catalog**. There are deliberately similar entries: generic vs. Makepad packaging, PostgreSQL vs. MySQL, and JavaScript heap debugging vs. system memory problems. The suite asks ten in-scope questions and three out-of-scope questions. Expected results are listed in [the fixture](routing-cases.json).

From a clone of the repo with Python 3.11+ and uv:

```sh
uv run --locked python docs/beta/routing-demo.py
```

The runner uses a temporary instance and home and the default local provider. It does not change your MCP client, index your own skills, call a model or require an API key. It prints each query, expected skill and actual recommendations. The three out-of-scope queries have no expected candidate.

**Observed with the public engine at `82ac0ae`, Windows, Python 3.13:** 9/10 at rank 1, 9/10 in the first three, and 3/3 correct abstentions. Discovery returned no fixture bodies; a read returned exactly the selected body. The query in Italian about tab order, visible focus and button names missed the accessibility skill. That miss is recorded in the results; the demo is not tuned to hide it.

This tests the local MCP tool functions in-process, not whether a particular host calls them or how many tokens a real session uses. The [two-skill setup check](README.md#installation-smoke-test) is separate. If you have time for one contribution, try an additional paraphrase or a close distractor and share the synthetic query and its expected result in [the beta issue](https://github.com/BVDTRIP/agent-capability-wiki/issues/5).
