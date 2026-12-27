# Third-party notices

Lycosa itself is under the [MIT License](LICENSE). These parts come from others.

## Icons of the desktop app

**Solar Linear Icons** by Solar Icons (480 Design)

- Source: <https://www.svgrepo.com/collection/solar-linear-icons/>. Some of them (`arrow`, `bolt`, `bot`, `branch`, `calendar`, `clock`, `code`, `globe`, `inbox`, `letter`, `pen`, `search`, `wrench`) are from the same set on Iconify, <https://icon-sets.iconify.design/solar/>. Each icon's own page is named next to it in `desktop-tauri/src/components/solarIcons.ts`.
- License: [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)
- Changes: the fixed color became the color of the text around the icon. The shapes are unchanged.

The app shows this credit under **This computer → Data**.

## The browser of the agent

**Playwright for Python** by Microsoft, with the **Node.js** program that it brings

- Source: <https://github.com/microsoft/playwright-python>, <https://nodejs.org/>
- License: Playwright is under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0), Node.js under the [MIT License](https://github.com/nodejs/node/blob/main/LICENSE). Their full texts, and those of the parts inside them, are in the installed folder `playwright/driver`.
- Changes: none. The app brings no browser of its own: it uses the Microsoft Edge or Google Chrome of the computer.
