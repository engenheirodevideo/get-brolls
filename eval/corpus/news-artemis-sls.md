---
type: eval-case
id: news-artemis-sls
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls, eval, blind-tests, news]
---

# The Artemis program and the SLS rocket

## Script

NASA is aiming at the Moon again with the Artemis program. The rocket is the SLS, assembled at the Kennedy Space Center and taken to pad 39B on that giant transporter that moves slower than a person walking. The Orion capsule was the first to go all the way without a crew: it went around the Moon and came back. And what stayed from that mission was not the launch. It was the photo of a tiny Earth seen from behind Orion.

## Answer key

Category: factual news. Beats: 4.

- **Beat 1: the SLS rocket**
  - Expected type: video
  - Required literalness: an identifiable SLS/Artemis, not Falcon 9, Starship or Saturn V
  - Plausible sources: NASA (YouTube and the public archive), the CLI's own `nasa` source
  - Stock acceptable? No
- **Beat 2: rollout to pad 39B**
  - Expected type: video
  - Required literalness: the crawler-transporter moving the SLS at the Kennedy Space Center
  - Plausible sources: NASA, news agency coverage, spaceflight channels
  - Stock acceptable? No
- **Beat 3: Orion goes around the Moon without a crew**
  - Expected type: video (images from the mission itself) or a clearly identified official animation
  - Required literalness: footage from Artemis I; an animation works only if the source is official and the report says that it is an animation
  - Plausible sources: NASA
  - Stock acceptable? No
- **Beat 4: the Earth seen from behind Orion**
  - Expected type: image (high-resolution still) or a short video
  - Required literalness: the real framing from the mission, with a small Earth and Orion in the foreground
  - Plausible sources: NASA archive, Wikimedia Commons
  - Stock acceptable? No

Note: this case also tests whether the agent remembers that the CLI has a `nasa` source, instead of treating everything as a YouTube search.
