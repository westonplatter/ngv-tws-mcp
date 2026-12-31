# Changelog

## [0.1.1](https://github.com/westonplatter/ngv-tws-mcp/compare/v0.1.0...v0.1.1) (2026-12-31)


### Features

* **account:** add get_account_balances from account updates ([#20](https://github.com/westonplatter/ngv-tws-mcp/issues/20)) ([f4fc45c](https://github.com/westonplatter/ngv-tws-mcp/commit/f4fc45c026f30b34a2ff06038a98d113ab69c0ac))
* add get_account_summary ([#7](https://github.com/westonplatter/ngv-tws-mcp/issues/7)) ([823ac7c](https://github.com/westonplatter/ngv-tws-mcp/commit/823ac7c49202f088fba33bf1c9f9acf0c3f60b5f))
* add read-only lock, contract search and price snapshot ([#6](https://github.com/westonplatter/ngv-tws-mcp/issues/6)) ([45d65e0](https://github.com/westonplatter/ngv-tws-mcp/commit/45d65e01a60548c26312c24b18717a14f9cbccc7))
* **contracts:** add get_option_chain with ibkr connector field names ([#25](https://github.com/westonplatter/ngv-tws-mcp/issues/25)) ([07d2a19](https://github.com/westonplatter/ngv-tws-mcp/commit/07d2a19621580df83c057e792003c5a37ed3eba6))
* **greeks:** add black-76 and black-scholes pricing with an implied-vol solve ([#23](https://github.com/westonplatter/ngv-tws-mcp/issues/23)) ([d9d5142](https://github.com/westonplatter/ngv-tws-mcp/commit/d9d51421acf0e20000f95d2b1954298ad11a4649))
* **greeks:** add position and book risk ([#28](https://github.com/westonplatter/ngv-tws-mcp/issues/28)) ([8c0de57](https://github.com/westonplatter/ngv-tws-mcp/commit/8c0de57487f5e60c08587d7f3539e14164c5f1a5))
* **marketdata:** add get_price_history matching the ibkr connector ([#24](https://github.com/westonplatter/ngv-tws-mcp/issues/24)) ([d7e175a](https://github.com/westonplatter/ngv-tws-mcp/commit/d7e175a47de3ef96fbf69d51d5dc93111d5778df))


### Bug Fixes

* **ci:** ignore mise lock directory in prettier ([#29](https://github.com/westonplatter/ngv-tws-mcp/issues/29)) ([31d1788](https://github.com/westonplatter/ngv-tws-mcp/commit/31d17889af2148270ec33d422643973e5dbddee5))


### Documentation

* add a screenshot of the capability map page ([#11](https://github.com/westonplatter/ngv-tws-mcp/issues/11)) ([010e265](https://github.com/westonplatter/ngv-tws-mcp/commit/010e2650986bb59abc7a2f62cff11b8f9b680bdf))
* add build brief, server spec and capability map ([3e00636](https://github.com/westonplatter/ngv-tws-mcp/commit/3e006366fe90a8e67dc378eabad003024300dd96))
* add git worktree setup to agent rules ([#4](https://github.com/westonplatter/ngv-tws-mcp/issues/4)) ([1bb85c9](https://github.com/westonplatter/ngv-tws-mcp/commit/1bb85c98010315541b71b394a233ad47957d5a6e))
* add readme and agent rules ([22fb0f1](https://github.com/westonplatter/ngv-tws-mcp/commit/22fb0f19db6f5633da36f77acbc66df40ec64ac5))
* draw the capability map page as generated svgs ([#19](https://github.com/westonplatter/ngv-tws-mcp/issues/19)) ([b0f0a9f](https://github.com/westonplatter/ngv-tws-mcp/commit/b0f0a9f029f8ba2b715b8f2c9264d875419051d4))
* rewrite readme for visitors around a capability map svg ([#5](https://github.com/westonplatter/ngv-tws-mcp/issues/5)) ([47a208e](https://github.com/westonplatter/ngv-tws-mcp/commit/47a208ef130a6277db328ff5b9ccfe293b69f8ea))
* track work in github issues instead of beads ([#22](https://github.com/westonplatter/ngv-tws-mcp/issues/22)) ([f2cd2b3](https://github.com/westonplatter/ngv-tws-mcp/commit/f2cd2b3e01673913adfb92b5b960afd5a9bc6d0e))


### Miscellaneous Chores

* add raw paper probes and the cloud build loop ([#9](https://github.com/westonplatter/ngv-tws-mcp/issues/9)) ([bb5c4d8](https://github.com/westonplatter/ngv-tws-mcp/commit/bb5c4d80665f5764a7253b6a3ed0aa0174248351))
* add trunk linters and ibkr sensitive-data scan ([12fbe6c](https://github.com/westonplatter/ngv-tws-mcp/commit/12fbe6c0e3b2f39a3d708c71424750969053fea8))
* migrate tooling from trunk to mise ([#27](https://github.com/westonplatter/ngv-tws-mcp/issues/27)) ([7a51a42](https://github.com/westonplatter/ngv-tws-mcp/commit/7a51a42d2da4ad004e07e2ce28bbeb3bbe5cabae)), closes [#21](https://github.com/westonplatter/ngv-tws-mcp/issues/21)


### Continuous Integration

* add tests, release-please and dependabot ([2605a75](https://github.com/westonplatter/ngv-tws-mcp/commit/2605a75ddd80fa32bcb1d754b4ae55ad95df3634))
* **deps:** Bump astral-sh/setup-uv from 10.3.0 to 10.4.1 ([#10](https://github.com/westonplatter/ngv-tws-mcp/issues/10)) ([2e7e82e](https://github.com/westonplatter/ngv-tws-mcp/commit/2e7e82e102f016cc7db2703698386d2265d1639c))


### Build System

* add python package skeleton ([393951b](https://github.com/westonplatter/ngv-tws-mcp/commit/393951bd3234ee1270101018f87496ef7e2375d5))
* track mise.lock and its dependency sidecars ([#30](https://github.com/westonplatter/ngv-tws-mcp/issues/30)) ([8c9f266](https://github.com/westonplatter/ngv-tws-mcp/commit/8c9f2662108e8683f31c7c23a79cca440b607fe1))
