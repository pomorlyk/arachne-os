export type UniverseTheme = "void-black" | "lab-white";

export type UniverseSeedKind = "void" | "enterprise" | "research" | "coding";

export type PlanetKind =
  | "origin"
  | "galaxy"
  | "data"
  | "skill"
  | "authority"
  | "redline"
  | "wormhole"
  | "memory"
  | "slot";

export type BacteriumMood =
  | "sleeping"
  | "curious"
  | "working"
  | "splitting"
  | "alert"
  | "happy";

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

export interface UniverseNode3D {
  id: string;
  label: string;
  subtitle: string;
  kind: PlanetKind;
  position: Vec3;
  radius: number;
  discovered: boolean;
  pulseIntensity: number;
  orbitSpeed?: number;
  parentId?: string | null;
  children?: UniverseNode3D[];
  childEdges?: UniverseEdge3D[];
  meta?: Record<string, string | number | boolean>;
  plasmidId?: string;
  cardId?: string;
  slotId?: string;
}

export interface UniverseEdge3D {
  id: string;
  from: string;
  to: string;
  kind: "synapse" | "dependency" | "lineage" | "wormhole";
  active: boolean;
}

export interface PixelBacteriumEntity {
  id: string;
  name: string;
  position: Vec3;
  velocity: Vec3;
  targetNodeId: string | null;
  mood: BacteriumMood;
  hue: string;
  isBaby?: boolean;
  trail: Vec3[];
  thought: string;
  nextHint: string;
}

export interface UniverseWorldState {
  seed: UniverseSeedKind;
  title: string;
  depthPath: string[];
  rootNodes: UniverseNode3D[];
  rootEdges: UniverseEdge3D[];
  bacteria: PixelBacteriumEntity[];
  discoveriesCount: number;
  lastNarrative: string;
  nextNarrative: string;
}
