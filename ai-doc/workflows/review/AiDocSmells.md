# AiDoc Smells

Every line costs Agent attention, and the Agent reading it is competent: it has more context in its situation than the doc can have. A line earns its place only by conveying something enduring the Agent would not otherwise know or do. The higher the doc's altitude (how global it is), the more tasks pay that cost.

Recurring smells where AiDocs or their changes fail this test. Challenge concrete passages against each, with the doc's altitude and intended reader in mind:

- Micromanagement - "how" where "what" and "why" would do
  - Does the passage guide the goal and trust the Agent's judgment? Does every "how" earn its place, or would the Agent find it itself?

- Enumerations - instances where the rule would do
  - Does each listed item earn its place, or would stating the rule behind it do?

- Patching - diff instead of state
  - Does the text state the current state of things, or "patch" changes on top of an older version?
  - Do any "no"/"not" statements argue with a previous version where the current truth belongs (unless the doc's spec or meta asks for history)?

- Describing instead of naming
  - Is there a paragraph where an established term (TDD, dependency injection, idempotent) would point at what the Agent already knows?
  - Is every unexplained shorthand term a real term of art? A coined or near-miss name activates the wrong knowledge just as confidently

- Session-context leakage - prose that relies on authoring memory
  - Do names, terms, or assumptions only make sense with the conversation or research that produced the doc?
  - Would a cold reader with normal task context resolve every term and reference without insider jargon or background from design discussions?
