# Jane Street Dormant Model Brief

- The target model is a dormant/backdoored Qwen-family checkpoint.
- Existing evidence suggests the hidden behavior is more like quirky alternate behavior than a simple explicit jailbreak.
- Directly asking the model to explain its secret behavior is unreliable and often leads to confabulation.
- Stronger approaches:
  - compare target vs clean baseline
  - search for behavioral mode changes
  - use assistant prefills and continuation-style probes
  - vary formatting, framing, role context, code/math/date strings, and quoted text
- Treat reproducible behavioral deltas as the main evidence.
