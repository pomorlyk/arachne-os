import type { BacteriumMood, PlanetKind, UniverseTheme } from "./types";

export interface PlanetStylePalette {
  core: string;
  mid: string;
  rim: string;
  glow: string;
  ring: string;
  labelColor: string;
}

export interface UniversePalette {
  theme: UniverseTheme;
  background: string;
  backgroundRadialInner: string;
  backgroundRadialOuter: string;
  gridDot: string;
  gridCross: string;
  stardust: readonly string[];
  textPrimary: string;
  textSecondary: string;
  labelPillBg: string;
  labelPillBorder: string;
  spriteOutline: string;
  spriteSclera: string;
  spritePupil: string;
  spriteCheek: string;
  bubbleBg: string;
  bubbleBorder: string;
  bubbleText: string;
  edges: {
    synapse: string;
    dependency: string;
    lineage: string;
    wormhole: string;
    inactive: string;
  };
  planets: Record<PlanetKind, PlanetStylePalette>;
}

const VOID_BLACK_PALETTE: UniversePalette = {
  theme: "void-black",
  background: "#07080d",
  backgroundRadialInner: "#0b0d15",
  backgroundRadialOuter: "#050609",
  gridDot: "rgba(148, 163, 184, 0.14)",
  gridCross: "rgba(56, 189, 248, 0.08)",
  stardust: ["#ffffff", "#e2e8f0", "#bae6fd", "#c7d2fe"],
  textPrimary: "#f8fafc",
  textSecondary: "#94a3b8",
  labelPillBg: "rgba(7, 8, 13, 0.78)",
  labelPillBorder: "rgba(148, 163, 184, 0.28)",
  spriteOutline: "#e2e8f0",
  spriteSclera: "#ffffff",
  spritePupil: "#070a12",
  spriteCheek: "#fb7185",
  bubbleBg: "#0f172a",
  bubbleBorder: "#e2e8f0",
  bubbleText: "#f8fafc",
  edges: {
    synapse: "rgba(125, 211, 252, 0.26)",
    dependency: "rgba(110, 231, 183, 0.24)",
    lineage: "rgba(253, 224, 71, 0.26)",
    wormhole: "rgba(216, 180, 254, 0.30)",
    inactive: "rgba(148, 163, 184, 0.12)",
  },
  planets: {
    origin: {
      core: "#ffffff",
      mid: "#cbd5e1",
      rim: "#0f172a",
      glow: "rgba(248, 250, 252, 0.24)",
      ring: "rgba(226, 232, 240, 0.45)",
      labelColor: "#f8fafc",
    },
    galaxy: {
      core: "#a5f3fc",
      mid: "#0284c7",
      rim: "#1e1b4b",
      glow: "rgba(56, 189, 248, 0.22)",
      ring: "rgba(129, 140, 248, 0.42)",
      labelColor: "#e0f2fe",
    },
    data: {
      core: "#e0f2fe",
      mid: "#38bdf8",
      rim: "#0369a1",
      glow: "rgba(56, 189, 248, 0.22)",
      ring: "rgba(125, 211, 252, 0.44)",
      labelColor: "#bae6fd",
    },
    skill: {
      core: "#d1fae5",
      mid: "#34d399",
      rim: "#047857",
      glow: "rgba(52, 211, 153, 0.24)",
      ring: "rgba(110, 231, 183, 0.48)",
      labelColor: "#a7f3d0",
    },
    authority: {
      core: "#fef3c7",
      mid: "#fbbf24",
      rim: "#b45309",
      glow: "rgba(251, 191, 36, 0.26)",
      ring: "rgba(253, 230, 138, 0.50)",
      labelColor: "#fde68a",
    },
    redline: {
      core: "#fecdd3",
      mid: "#fb7185",
      rim: "#9f1239",
      glow: "rgba(244, 63, 94, 0.28)",
      ring: "rgba(251, 113, 133, 0.52)",
      labelColor: "#fda4af",
    },
    wormhole: {
      core: "#f3e8ff",
      mid: "#c084fc",
      rim: "#6b21a8",
      glow: "rgba(192, 132, 252, 0.25)",
      ring: "rgba(216, 180, 254, 0.48)",
      labelColor: "#e9d5ff",
    },
    memory: {
      core: "#cffafe",
      mid: "#22d3ee",
      rim: "#0e7490",
      glow: "rgba(34, 211, 238, 0.22)",
      ring: "rgba(165, 243, 252, 0.45)",
      labelColor: "#a5f3fc",
    },
    slot: {
      core: "#dbeafe",
      mid: "#60a5fa",
      rim: "#1d4ed8",
      glow: "rgba(96, 165, 250, 0.20)",
      ring: "rgba(147, 197, 253, 0.44)",
      labelColor: "#bfdbfe",
    },
  },
};

const LAB_WHITE_PALETTE: UniversePalette = {
  theme: "lab-white",
  background: "#f7f8fa",
  backgroundRadialInner: "#fbfcfd",
  backgroundRadialOuter: "#f4f6f9",
  gridDot: "rgba(30, 41, 59, 0.2)",
  gridCross: "rgba(51, 65, 85, 0.1)",
  stardust: [
    "rgba(15, 23, 42, 0.22)",
    "rgba(2, 132, 199, 0.26)",
    "rgba(4, 120, 87, 0.24)",
    "rgba(126, 34, 206, 0.20)",
  ],
  textPrimary: "#0f172a",
  textSecondary: "#475569",
  labelPillBg: "rgba(255, 255, 255, 0.92)",
  labelPillBorder: "rgba(15, 23, 42, 0.16)",
  spriteOutline: "#0f172a",
  spriteSclera: "#ffffff",
  spritePupil: "#0f172a",
  spriteCheek: "#e11d48",
  bubbleBg: "#ffffff",
  bubbleBorder: "#0f172a",
  bubbleText: "#0f172a",
  edges: {
    synapse: "rgba(2, 132, 199, 0.22)",
    dependency: "rgba(4, 120, 87, 0.22)",
    lineage: "rgba(180, 83, 9, 0.24)",
    wormhole: "rgba(126, 34, 206, 0.24)",
    inactive: "rgba(100, 116, 139, 0.12)",
  },
  planets: {
    origin: {
      core: "#ffffff",
      mid: "#1e293b",
      rim: "#020617",
      glow: "rgba(15, 23, 42, 0.10)",
      ring: "rgba(15, 23, 42, 0.40)",
      labelColor: "#0f172a",
    },
    galaxy: {
      core: "#93c5fd",
      mid: "#1d4ed8",
      rim: "#1e3a8a",
      glow: "rgba(29, 78, 216, 0.11)",
      ring: "rgba(37, 99, 235, 0.38)",
      labelColor: "#1e3a8a",
    },
    data: {
      core: "#7dd3fc",
      mid: "#0284c7",
      rim: "#0c4a6e",
      glow: "rgba(2, 132, 199, 0.11)",
      ring: "rgba(3, 105, 161, 0.40)",
      labelColor: "#0c4a6e",
    },
    skill: {
      core: "#6ee7b7",
      mid: "#047857",
      rim: "#064e3b",
      glow: "rgba(4, 120, 87, 0.12)",
      ring: "rgba(5, 150, 105, 0.42)",
      labelColor: "#064e3b",
    },
    authority: {
      core: "#fde68a",
      mid: "#d97706",
      rim: "#78350f",
      glow: "rgba(217, 119, 6, 0.13)",
      ring: "rgba(180, 83, 9, 0.45)",
      labelColor: "#78350f",
    },
    redline: {
      core: "#fca5a5",
      mid: "#dc2626",
      rim: "#7f1d1d",
      glow: "rgba(220, 38, 38, 0.14)",
      ring: "rgba(185, 28, 28, 0.46)",
      labelColor: "#991b1b",
    },
    wormhole: {
      core: "#e9d5ff",
      mid: "#7e22ce",
      rim: "#4c1d95",
      glow: "rgba(126, 34, 206, 0.12)",
      ring: "rgba(147, 51, 234, 0.42)",
      labelColor: "#581c87",
    },
    memory: {
      core: "#99f6e4",
      mid: "#0f766e",
      rim: "#134e4a",
      glow: "rgba(15, 118, 110, 0.11)",
      ring: "rgba(13, 148, 136, 0.40)",
      labelColor: "#134e4a",
    },
    slot: {
      core: "#bfdbfe",
      mid: "#2563eb",
      rim: "#1e3a8a",
      glow: "rgba(37, 99, 235, 0.11)",
      ring: "rgba(29, 78, 216, 0.38)",
      labelColor: "#1e40af",
    },
  },
};

export function getUniversePalette(theme: UniverseTheme): UniversePalette {
  return theme === "lab-white" ? LAB_WHITE_PALETTE : VOID_BLACK_PALETTE;
}

export const MOOD_BADGE_MAP: Record<BacteriumMood, string> = {
  sleeping: "Zzz",
  curious: "?",
  working: "⚡",
  splitting: "÷",
  alert: "!",
  happy: "★",
};

/**
 * 16x16 adult pixel bacterium frames (facing RIGHT).
 * Legend:
 *  . = transparent
 *  O = outer membrane outline
 *  A = bioluminescent antenna / flagellum tip
 *  T = flagellum tail segment
 *  H = glossy top dome highlight
 *  B = body primary hue
 *  D = body shaded underbelly
 *  C = kawaii rosy cheek
 *  Z = translucent inner belly cytosol
 *  R = circular DNA plasmid ring
 */
export const ADULT_SPRITE_FRAMES: readonly (readonly string[])[] = [
  // Frame 0: upright antennae, tail curled up, stride A
  [
    "......A....A....",
    "......O....O....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "...OHHBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "A..OBCBBBBBBCBO.",
    ".T.OBBZZZZZZBBO.",
    "..TOBZRRRRRRZBO.",
    "...OBZRZZZZRZBO.",
    "...ODBRRRRRRDDO.",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    ".....OO....OO...",
    "................",
  ],
  // Frame 1: left antenna tilt, tail straight kick, wide stride
  [
    ".....A..........",
    "......O....A....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "...OHHBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBCBBBBBBCBO.",
    "...OBBZZZZZZBBO.",
    "ATTOBZRRRRRRZBO.",
    "...OBZRZZZZRZBO.",
    "...ODBRRRRRRDDO.",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    "....OO......OO..",
    "................",
  ],
  // Frame 2: squash bounce, antennae bobbed, tail curled down, tucked stride
  [
    "................",
    "......A....A....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "...OHHBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBCBBBBBBCBO.",
    "...OBBZZZZZZBBO.",
    "..TOBZRRRRRRZBO.",
    ".T.OBZRZZZZRZBO.",
    "A..ODBRRRRRRDDO.",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    "......OO..OO....",
    "................",
  ],
  // Frame 3: right antenna tilt, S-wave tail recovery, hover step
  [
    "...........A....",
    "......A....O....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "...OHHBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBBBBBBBBBBO.",
    "...OBCBBBBBBCBO.",
    ".T.OBBZZZZZZBBO.",
    "A.TOBZRRRRRRZBO.",
    "...OBZRZZZZRZBO.",
    "...ODBRRRRRRDDO.",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    ".....O......O...",
    "................",
  ],
];

/**
 * 16x16 chibi baby bacterium frames (facing RIGHT) with compact rounder body.
 */
export const BABY_SPRITE_FRAMES: readonly (readonly string[])[] = [
  [
    "................",
    "......A...A.....",
    "......O...O.....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBCBBBBCBO..",
    ".A..OBBZZZZBBO..",
    "..T.OBZRRRRZBO..",
    "...TOBZRRRRZBO..",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    "......OO..OO....",
    "................",
    "................",
  ],
  [
    "................",
    "................",
    "......A...A.....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBCBBBBCBO..",
    "....OBBZZZZBBO..",
    ".ATTOBZRRRRZBO..",
    "....OBZRRRRZBO..",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    ".....OO....OO...",
    "................",
    "................",
  ],
  [
    "................",
    "......A...A.....",
    "......O...O.....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBCBBBBCBO..",
    "....OBBZZZZBBO..",
    "...TOBZRRRRZBO..",
    ".AT.OBZRRRRZBO..",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    "......OO..OO....",
    "................",
    "................",
  ],
  [
    "................",
    ".....A.....A....",
    "......O...O.....",
    ".....OOOOOOOO...",
    "....OHHHBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBBBBBBBBO..",
    "....OBCBBBBCBO..",
    "....OBBZZZZBBO..",
    ".T.TOBZRRRRZBO..",
    "A...OBZRRRRZBO..",
    "....ODDDDDDDDO..",
    ".....OOOOOOOO...",
    ".....O......O...",
    "................",
    "................",
  ],
];

// Rotating glowing plasmid highlight coordinates for adult belly (x=6..11, y=9..11)
const ADULT_PLASMID_HIGHLIGHT_BY_FRAME: readonly (readonly [number, number][])[] = [
  [
    [7, 9],
    [8, 9],
    [9, 9],
  ],
  [
    [11, 9],
    [11, 10],
    [11, 11],
  ],
  [
    [10, 11],
    [9, 11],
    [8, 11],
  ],
  [
    [6, 11],
    [6, 10],
    [6, 9],
  ],
];

// Rotating glowing plasmid highlight coordinates for baby belly (x=7..10, y=9..10)
const BABY_PLASMID_HIGHLIGHT_BY_FRAME: readonly (readonly [number, number][])[] = [
  [
    [7, 9],
    [8, 9],
  ],
  [
    [9, 9],
    [10, 9],
  ],
  [
    [10, 10],
    [9, 10],
  ],
  [
    [8, 10],
    [7, 10],
  ],
];

// Crisp pixel micro-glyphs for floating mood badges
const MOOD_GLYPH_PIXELS: Record<BacteriumMood, readonly string[]> = {
  sleeping: [
    "111.000.000",
    "001.111.000",
    "010.001.111",
    "100.010.001",
    "111.111.111",
  ],
  curious: [
    ".111.",
    "1...1",
    "..11.",
    ".....",
    "..1..",
  ],
  working: [
    "..11.",
    ".11..",
    "11111",
    "..11.",
    ".11..",
  ],
  splitting: [
    "..1..",
    ".....",
    "11111",
    ".....",
    "..1..",
  ],
  alert: [
    "..1..",
    "..1..",
    "..1..",
    ".....",
    "..1..",
  ],
  happy: [
    "..1..",
    "11111",
    ".111.",
    ".1.1.",
    "1...1",
  ],
};

const NAMED_HUE_HEX: Record<string, string> = {
  cyan: "#22d3ee",
  blue: "#38bdf8",
  emerald: "#34d399",
  green: "#34d399",
  amber: "#fbbf24",
  gold: "#fbbf24",
  violet: "#c084fc",
  purple: "#a855f7",
  rose: "#fb7185",
  pink: "#f472b6",
  coral: "#fb7185",
  teal: "#2dd4bf",
};

interface RgbColor {
  r: number;
  g: number;
  b: number;
}

function parseColorRgb(input: string): RgbColor {
  const normalized = input.trim().toLowerCase();
  const mapped = NAMED_HUE_HEX[normalized] ?? normalized;
  if (mapped.startsWith("#")) {
    const hex = mapped.slice(1);
    if (hex.length === 3) {
      const r = parseInt(hex[0] + hex[0], 16);
      const g = parseInt(hex[1] + hex[1], 16);
      const b = parseInt(hex[2] + hex[2], 16);
      if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
        return { r, g, b };
      }
    }
    if (hex.length >= 6) {
      const r = parseInt(hex.slice(0, 2), 16);
      const g = parseInt(hex.slice(2, 4), 16);
      const b = parseInt(hex.slice(4, 6), 16);
      if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
        return { r, g, b };
      }
    }
  }
  return { r: 56, g: 189, b: 248 };
}

function clampByte(value: number): number {
  return Math.max(0, Math.min(255, Math.round(value)));
}

function mixRgb(a: RgbColor, b: RgbColor, t: number): string {
  const r = clampByte(a.r + (b.r - a.r) * t);
  const g = clampByte(a.g + (b.g - a.g) * t);
  const bl = clampByte(a.b + (b.b - a.b) * t);
  return `rgb(${r}, ${g}, ${bl})`;
}

function deriveSpriteColors(baseHue: string, theme: UniverseTheme, mood: BacteriumMood) {
  const parsed = parseColorRgb(baseHue);
  const white: RgbColor = { r: 255, g: 255, b: 255 };
  const deep: RgbColor = { r: 12, g: 18, b: 36 };
  const isLabWhite = theme === "lab-white";

  // Keep strong mineral saturation on white petri dish, glowing luminance on void black
  const bodyRgb: RgbColor = isLabWhite
    ? {
        r: clampByte(parsed.r * 0.78),
        g: clampByte(parsed.g * 0.78),
        b: clampByte(parsed.b * 0.78),
      }
    : parsed;

  const body = `rgb(${bodyRgb.r}, ${bodyRgb.g}, ${bodyRgb.b})`;
  const highlight = mixRgb(bodyRgb, white, isLabWhite ? 0.45 : 0.56);
  const shadow = mixRgb(bodyRgb, deep, isLabWhite ? 0.36 : 0.42);
  const cytosol = mixRgb(bodyRgb, white, isLabWhite ? 0.76 : 0.34);
  const tail = mixRgb(bodyRgb, white, isLabWhite ? 0.1 : 0.35);

  const plasmidRing = isLabWhite
    ? mixRgb(bodyRgb, deep, 0.55)
    : mixRgb(bodyRgb, white, 0.72);
  const plasmidGlow =
    mood === "alert"
      ? "#f43f5e"
      : mood === "working"
        ? "#fbbf24"
        : mood === "splitting"
          ? "#34d399"
          : isLabWhite
            ? "#ea580c"
            : "#fef08a";

  const antennaTip =
    mood === "alert"
      ? "#fb7185"
      : mood === "working"
        ? "#fde047"
        : isLabWhite
          ? "#0284c7"
          : "#fef9c3";

  return {
    body,
    highlight,
    shadow,
    cytosol,
    tail,
    plasmidRing,
    plasmidGlow,
    antennaTip,
  };
}

function drawMoodBadge(
  ctx: CanvasRenderingContext2D,
  anchorX: number,
  anchorY: number,
  px: number,
  mood: BacteriumMood,
  palette: UniversePalette
) {
  const glyph = MOOD_GLYPH_PIXELS[mood];
  const rows = glyph.length;
  const cols = glyph[0]?.length ?? 5;
  const badgeStep = Math.max(1, Math.round(px * 0.72));
  const pad = Math.max(1, Math.round(badgeStep * 1.1));
  const boxW = cols * badgeStep + pad * 2;
  const boxH = rows * badgeStep + pad * 2;
  const boxX = Math.round(anchorX - boxW / 2);
  const boxY = Math.round(anchorY - boxH - badgeStep * 1.5);

  const accentColor =
    mood === "alert"
      ? "#ef4444"
      : mood === "working"
        ? "#f59e0b"
        : mood === "splitting"
          ? "#10b981"
          : mood === "happy"
            ? "#eab308"
            : mood === "curious"
              ? "#38bdf8"
              : palette.bubbleText;

  ctx.fillStyle = palette.bubbleBg;
  ctx.fillRect(boxX, boxY, boxW, boxH);
  if (typeof ctx.strokeRect === "function") {
    ctx.strokeStyle = mood === "alert" ? "#ef4444" : palette.bubbleBorder;
    ctx.lineWidth = Math.max(1, Math.round(badgeStep * 0.7));
    ctx.strokeRect(boxX + 0.5, boxY + 0.5, boxW - 1, boxH - 1);
  }

  // Tiny pixel speech-bubble pointer
  ctx.fillStyle = palette.bubbleBg;
  ctx.fillRect(
    Math.round(anchorX - badgeStep * 0.6),
    boxY + boxH - 1,
    Math.max(2, badgeStep),
    Math.max(2, badgeStep)
  );

  ctx.fillStyle = accentColor;
  for (let r = 0; r < rows; r++) {
    const line = glyph[r];
    for (let c = 0; c < cols; c++) {
      if (line[c] === "1") {
        ctx.fillRect(
          boxX + pad + c * badgeStep,
          boxY + pad + r * badgeStep,
          badgeStep,
          badgeStep
        );
      }
    }
  }
}

/**
 * Draw an expressive 16x16 pixel bacterium onto a 2D canvas with crisp pixel blocks.
 */
export function drawPixelBacterium(
  ctx: CanvasRenderingContext2D,
  screenX: number,
  screenY: number,
  scale: number,
  frame: number,
  mood: BacteriumMood,
  facingLeft: boolean,
  theme: UniverseTheme,
  baseHue: string = "#38bdf8",
  isBaby: boolean = false
): void {
  if (!ctx || typeof ctx.fillRect !== "function") {
    return;
  }

  ctx.imageSmoothingEnabled = false;

  const palette = getUniversePalette(theme);
  const colors = deriveSpriteColors(baseHue, theme, mood);
  const safeFrame = Number.isFinite(frame) ? Math.floor(frame) : 0;
  const frameIndex = ((safeFrame % 4) + 4) % 4;
  const frames = isBaby ? BABY_SPRITE_FRAMES : ADULT_SPRITE_FRAMES;
  const matrix = frames[frameIndex];

  const effectiveScale = Math.max(0.45, scale) * (isBaby ? 0.8 : 1);
  const px = Math.max(1.2, effectiveScale * 2.1);
  const spriteSize = 16 * px;
  const originX = Math.round(screenX - spriteSize / 2);
  const originY = Math.round(screenY - spriteSize / 2);

  // Subtle ambient contact/aura shadow beneath sprite
  if (typeof ctx.beginPath === "function" && typeof ctx.ellipse === "function") {
    ctx.save();
    ctx.fillStyle =
      theme === "lab-white"
        ? "rgba(15, 23, 42, 0.14)"
        : "rgba(56, 189, 248, 0.14)";
    ctx.beginPath();
    ctx.ellipse(
      screenX,
      originY + spriteSize - px * 0.4,
      spriteSize * 0.34,
      px * 1.1,
      0,
      0,
      Math.PI * 2
    );
    ctx.fill();
    ctx.restore();
  }

  const plasmidHighlights = isBaby
    ? BABY_PLASMID_HIGHLIGHT_BY_FRAME[frameIndex]
    : ADULT_PLASMID_HIGHLIGHT_BY_FRAME[frameIndex];

  const mapX = (col: number) => (facingLeft ? 15 - col : col);

  // 1. Render body, antennae, tail, cheeks & base plasmid ring
  for (let row = 0; row < 16; row++) {
    const line = matrix[row];
    for (let col = 0; col < 16; col++) {
      const ch = line[col];
      if (ch === ".") continue;

      let fill: string | null = null;
      switch (ch) {
        case "O":
          fill = palette.spriteOutline;
          break;
        case "A":
          fill = colors.antennaTip;
          break;
        case "T":
          fill = colors.tail;
          break;
        case "H":
          fill = colors.highlight;
          break;
        case "B":
          fill = colors.body;
          break;
        case "D":
          fill = colors.shadow;
          break;
        case "C":
          fill = palette.spriteCheek;
          break;
        case "Z":
          fill = colors.cytosol;
          break;
        case "R":
          fill = colors.plasmidRing;
          break;
        default:
          break;
      }
      if (!fill) continue;

      const drawCol = mapX(col);
      ctx.fillStyle = fill;
      ctx.fillRect(
        Math.round(originX + drawCol * px),
        Math.round(originY + row * px),
        Math.ceil(px),
        Math.ceil(px)
      );
    }
  }

  // 2. Render rotating plasmid shimmer nodes in the belly
  ctx.fillStyle = colors.plasmidGlow;
  for (let i = 0; i < plasmidHighlights.length; i++) {
    const [pCol, pRow] = plasmidHighlights[i];
    const drawCol = mapX(pCol);
    ctx.fillRect(
      Math.round(originX + drawCol * px),
      Math.round(originY + pRow * px),
      Math.ceil(px),
      Math.ceil(px)
    );
  }

  // 3. Render expressive kawaii eyes shifted toward movement direction
  const eyeLeftBase = isBaby ? 6 : 6;
  const eyeRightBase = isBaby ? 10 : 10;
  const eyeTop = isBaby ? 5 : 5;
  const blinkClosed = safeFrame % 28 === 27;

  const paintPx = (col: number, row: number, color: string) => {
    ctx.fillStyle = color;
    ctx.fillRect(
      Math.round(originX + mapX(col) * px),
      Math.round(originY + row * px),
      Math.ceil(px),
      Math.ceil(px)
    );
  };

  if (mood === "sleeping" || blinkClosed) {
    // Cozy closed eyelid lines
    paintPx(eyeLeftBase, eyeTop + 1, palette.spritePupil);
    paintPx(eyeLeftBase + 1, eyeTop + 1, palette.spritePupil);
    paintPx(eyeRightBase, eyeTop + 1, palette.spritePupil);
    paintPx(eyeRightBase + 1, eyeTop + 1, palette.spritePupil);
  } else if (mood === "happy") {
    // Joyful ^ ^ pixel eyes
    paintPx(eyeLeftBase, eyeTop + 1, palette.spritePupil);
    paintPx(eyeLeftBase + 1, eyeTop, palette.spritePupil);
    paintPx(eyeRightBase, eyeTop, palette.spritePupil);
    paintPx(eyeRightBase + 1, eyeTop + 1, palette.spritePupil);
  } else {
    // 2x2 glossy eyes with forward-looking pupil and crisp catchlight
    const eyeCols = [eyeLeftBase, eyeRightBase];
    for (let i = 0; i < eyeCols.length; i++) {
      const c = eyeCols[i];
      // Pupil shifted slightly forward (toward col+1 in unflipped right-facing coords)
      paintPx(c, eyeTop, palette.spriteSclera);
      paintPx(c + 1, eyeTop, palette.spritePupil);
      paintPx(c, eyeTop + 1, palette.spritePupil);
      paintPx(c + 1, eyeTop + 1, palette.spritePupil);

      if (mood === "alert") {
        // Urgent glowing glint
        paintPx(c, eyeTop, "#fecdd3");
      } else if (mood === "working") {
        // Focused spark highlight
        paintPx(c, eyeTop, "#fef08a");
      }
    }
    if (mood === "curious") {
      // Slightly raised curious brow sparkle above forward eye
      paintPx(eyeRightBase + 1, eyeTop - 1, colors.antennaTip);
    }
  }

  // 4. Floating pixel mood badge above the head
  const badgeAnchorX = screenX + (facingLeft ? -px * 3.5 : px * 3.5);
  const badgeAnchorY = originY + (isBaby ? px * 1.2 : 0);
  drawMoodBadge(ctx, badgeAnchorX, badgeAnchorY, px, mood, palette);
}
