# Third-party notices

Lycosa itself is under the [MIT License](LICENSE). These parts come from others.

## Icons of the desktop app

**Solar Linear Icons** by Solar Icons (480 Design)

- Source: <https://www.svgrepo.com/collection/solar-linear-icons/>. Some of them (`arrow`, `bell`, `bolt`, `bookmark`, `bot`, `branch`, `broom`, `calendar`, `clip`, `clock`, `code`, `download`, `eraser`, `gallery`, `gauge`, `globe`, `inbox`, `letter`, `lines`, `next`, `pen`, `routine`, `search`, `square`, `steer`, `undo`, `update`, `upright`, `usage`, `wrench`) are from the same set on Iconify, <https://icon-sets.iconify.design/solar/>. Each icon's own page is named next to it in `desktop-tauri/src/components/solarIcons.ts`.
- License: [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)
- Changes: the fixed color became the color of the text around the icon. The shapes are unchanged.

The app shows this credit under **Settings → This computer → Data**.

## Logos of the providers

The pictures in `desktop-tauri/public/provider-logos/` are the logos of the companies whose
models Lycosa works with.

- Source: collected by the owner of Lycosa from each company.
- They belong to their companies and are **not** under Lycosa's MIT license. They only show which provider a number on the Usage page is about. Lycosa isn't made, supported or checked by these companies.
- Changes: made smaller, and put on a square with round corners so that they can be seen on a dark and on a light page. The shapes and colors are unchanged.

## Diagrams and code in an answer

**Mermaid** by Knut Sveidqvist and others, **highlight.js** by Ivan Sagalaev and others, and **lowlight** by Titus Wormer

- Source: <https://github.com/mermaid-js/mermaid>, <https://github.com/highlightjs/highlight.js>, <https://github.com/wooorm/lowlight>
- License: Mermaid and lowlight are under the [MIT License](https://opensource.org/license/mit), highlight.js under the [BSD 3-Clause License](https://github.com/highlightjs/highlight.js/blob/main/LICENSE), Copyright (c) 2006, Ivan Sagalaev.
- Changes: none. They are built into the app's page.

## Reading scanned PDF files on Windows

**pypdfium2** by geisserml, with **PDFium** by the PDFium authors, and **PyWinRT** by Microsoft and David Lechner

- Source: <https://github.com/pypdfium2-team/pypdfium2>, <https://pdfium.googlesource.com/pdfium/>, <https://github.com/pywinrt/pywinrt>
- License: pypdfium2 names the [BSD 3-Clause License](https://opensource.org/license/bsd-3-clause) and the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0), PDFium is under the BSD 3-Clause License, PyWinRT under the [MIT License](https://opensource.org/license/mit). Their full texts are in the installed folders `pypdfium2-*.dist-info` and `winrt_*.dist-info`.
- Changes: none. The text recognition itself is the one of Windows; Lycosa brings none.

## The browser of the agent

**Playwright for Python** by Microsoft, with the **Node.js** program that it brings

- Source: <https://github.com/microsoft/playwright-python>, <https://nodejs.org/>
- License: Playwright is under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0), Node.js under the [MIT License](https://github.com/nodejs/node/blob/main/LICENSE). Their full texts, and those of the parts inside them, are in the installed folder `playwright/driver`.
- Changes: none. The app brings no browser of its own: it uses the Microsoft Edge or Google Chrome of the computer.
