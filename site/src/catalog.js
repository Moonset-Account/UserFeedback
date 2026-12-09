// Catalog of the two halls. All paths are relative to the site root and point
// at each hall's final release directory (dist/<hall>/). The west hall has two
// menu names that are aliases for the same catalog entry.
export const HALLS = {
  west: {
    id: "west",
    textColor: "#8a2f2a",
    styleUrl: "/dist/west/style.css",
    stampUrl: "/dist/west/stamp.svg",
    downloadUrl: "/dist/west/stamp.svg",
    // Present in the release directory but never enabled: the application must
    // not fetch either file.
    disabledThemes: [
      "/dist/west/style-theme-a.css",
      "/dist/west/style-theme-b.css",
    ],
  },
  east: {
    id: "east",
    textColor: "#1f4e79",
    styleUrl: "/dist/east/style.css",
    stampUrl: "/dist/east/stamp.svg",
    downloadUrl: "/dist/east/stamp.svg",
    disabledThemes: [],
  },
};

// Menu name -> catalog id. The west hall appears under two menu names; both
// resolve to the identical west catalog entry, so revisiting via either name
// adds zero new style transfers.
export const MENU = [
  { label: "西馆", hallId: "west" },
  { label: "西楼展厅", hallId: "west" },
  { label: "东馆", hallId: "east" },
];

export function resolveHall(hallId) {
  const hall = HALLS[hallId];
  if (!hall) throw new Error(`unknown hall: ${hallId}`);
  return hall;
}
