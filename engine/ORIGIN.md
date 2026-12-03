# Origin

This directory is a modified copy of [ps2-native-recomp](https://github.com/exoteric33/ps2-native-recomp) at commit
`3639933ec48cf16996cbfef7e74f8c1a7800cdcd`, itself built on [ps2-web-recomp](https://github.com/snuri00/ps2-web-recomp). Both are MIT; see
[LICENSE](LICENSE). The browser build, the Windows app and unused scripts were left out.

Main changes: interrupt timing around VIF1 and DMA, GPU cost and picture effects, 2x copies without blur, texture replacement fixes, AVX2 builds, a
multitap with four players, the in-game menu pages (controllers, graphics).

Third-party parts fetched or linked at build time: wgpu-native (MIT / Apache-2.0), SDL2 (zlib).
`host/quickmenu_font.hpp` holds glyphs of Fira Sans Condensed (SIL Open Font License 1.1).
