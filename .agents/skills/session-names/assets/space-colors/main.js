// Gives spaces the colors in plan.json, then closes. names.py of the session-names skill writes that file and opens this mod,
// because the app has no command for a space's color: its menu sets the same shared value.

import { View, div } from "gpui-kit";
import { appHome, closeOverlay, props, setShared, shared, spaces } from "herdr";
import { readFile } from "fs/promises";

export default class SpaceColors extends View {
  init(_props, cx) {
    const { overlay } = props() ?? {};
    cx.spawn(async () => {
      try {
        const plan = JSON.parse(await readFile(`${appHome()}/mods/space-colors/plan.json`, "utf8"));
        const colors = { ...(shared("space.colors") ?? {}) };
        for (const { id } of spaces()) if (plan[id]) colors[id] = plan[id];
        setShared("space.colors", colors);
      } finally {
        if (overlay) closeOverlay(overlay);
      }
    });
  }

  render() {
    return div();
  }
}
