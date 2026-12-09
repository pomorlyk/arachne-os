import React, { useEffect, useRef, useState } from "react";
import { drawPixelBacterium, getUniversePalette } from "./pixelSprites";
import type { UniversePalette } from "./pixelSprites";
import type {
  BacteriumMood,
  PixelBacteriumEntity,
  UniverseEdge3D,
  UniverseNode3D,
  UniverseTheme,
  Vec3,
} from "./types";

export interface UniverseCanvas3DProps {
  theme: UniverseTheme;
  nodes: UniverseNode3D[];
  edges: UniverseEdge3D[];
  bacteria: PixelBacteriumEntity[];
  selectedNodeId: string | null;
  paused: boolean;
  diveNonce: number;
  onSelectNode: (node: UniverseNode3D | null) => void;
  onDiveIntoNode: (node: UniverseNode3D) => void;
  onBacteriumInspect?: (bacterium: PixelBacteriumEntity) => void;
}

interface CameraState {
  yaw: number;
  pitch: number;
  distance: number;
  target: Vec3;
  desiredTarget: Vec3;
  desiredDistance: number;
}

interface ProjectedPoint {
  x: number;
  y: number;
  z: number;
  scale: number;
  visible: boolean;
}

interface StarParticle {
  pos: Vec3;
  size: number;
  phase: number;
  colorIndex: number;
}

interface ProbeRipple {
  pos: Vec3;
  color: string;
  age: number;
  maxAge: number;
  maxRadius: number;
}

interface SimBacterium {
  id: string;
  name: string;
  mood: BacteriumMood;
  hue: string;
  isBaby: boolean;
  thought: string;
  nextHint: string;
  pos: Vec3;
  vel: Vec3;
  trail: Vec3[];
  targetNodeId: string | null;
  phase: "cruise" | "dash" | "sniff";
  phaseTimer: number;
  dashCooldown: number;
  rippleAccum: number;
  orbitAngle: number;
  orbitTilt: number;
  swirlSign: 1 | -1;
  animFrame: number;
  facingLeft: boolean;
}

interface HitRegion {
  kind: "node" | "bacterium";
  id: string;
  x: number;
  y: number;
  radius: number;
  camZ: number;
}

interface LabelBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface LabelCandidate {
  node: UniverseNode3D;
  screenX: number;
  screenY: number;
  screenR: number;
  camZ: number;
  priority: number;
  color: string;
}

const STAR_COUNT = 64;

function createStardustField(): StarParticle[] {
  const stars: StarParticle[] = [];
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < STAR_COUNT; i++) {
    const t = (i + 0.5) / STAR_COUNT;
    const y = 1 - 2 * t;
    const rSlice = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = goldenAngle * i;
    const radius = 560 + ((i * 197) % 680);
    stars.push({
      pos: {
        x: Math.cos(theta) * rSlice * radius,
        y: y * radius,
        z: Math.sin(theta) * rSlice * radius,
      },
      size: 0.65 + ((i * 31) % 7) * 0.1,
      phase: (i * 0.73) % (Math.PI * 2),
      colorIndex: i % 4,
    });
  }
  return stars;
}

const STARDUST_FIELD = createStardustField();

function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val));
}

function projectPoint(
  world: Vec3,
  cam: CameraState,
  width: number,
  height: number,
  fov: number
): ProjectedPoint {
  const dx = world.x - cam.target.x;
  const dy = world.y - cam.target.y;
  const dz = world.z - cam.target.z;

  const cosY = Math.cos(cam.yaw);
  const sinY = Math.sin(cam.yaw);
  const x1 = dx * cosY + dz * sinY;
  const z1 = -dx * sinY + dz * cosY;

  const cosP = Math.cos(cam.pitch);
  const sinP = Math.sin(cam.pitch);
  const y2 = dy * cosP - z1 * sinP;
  const z2 = dy * sinP + z1 * cosP;

  const camZ = cam.distance - z2;
  if (camZ <= 24) {
    return { x: width * 0.5, y: height * 0.5, z: camZ, scale: 0, visible: false };
  }
  const scale = fov / camZ;
  return {
    x: width * 0.5 + x1 * scale,
    y: height * 0.5 - y2 * scale,
    z: camZ,
    scale,
    visible: true,
  };
}

function projectHorizontalVelocity(vel: Vec3, yaw: number): number {
  return vel.x * Math.cos(yaw) + vel.z * Math.sin(yaw);
}

function computeIdealDistance(nodes: UniverseNode3D[]): number {
  if (nodes.length <= 1) {
    return 540;
  }
  let maxExtent = 175;
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i];
    const dist = Math.hypot(n.position.x, n.position.y, n.position.z) + n.radius;
    if (dist > maxExtent) maxExtent = dist;
  }
  return clamp(maxExtent * 2.85, 560, 1400);
}

function getPlanetBadgeLabel(node: UniverseNode3D, expanded = false): string {
  if (expanded) {
    return node.label;
  }
  const raw = node.label.trim();
  const sepIdx = raw.indexOf(" · ");
  const compact = sepIdx > 0 ? raw.slice(0, sepIdx) : raw;
  return compact.length > 8 ? `${compact.slice(0, 8)}…` : compact;
}

function drawPointParticleVisual(
  ctx: CanvasRenderingContext2D,
  node: UniverseNode3D,
  proj: ProjectedPoint,
  palette: UniversePalette,
  timeSec: number,
  isSelected: boolean,
  isHovered: boolean
) {
  const style = palette.planets[node.kind] ?? palette.planets.data;
  const pulse =
    1 +
    Math.sin(timeSec * (1.8 + node.pulseIntensity * 1.4) + node.position.x * 0.03) *
      0.06 *
      (0.5 + node.pulseIntensity);
  const basePointR = node.kind === "origin" ? 5.2 : 3.6;
  const r = clamp(basePointR * proj.scale * pulse, 2.2, 7.5);
  const isLabWhite = palette.theme === "lab-white";
  const baseAlpha = node.discovered ? 1 : 0.55;

  ctx.save();
  ctx.globalAlpha = baseAlpha;

  // Restrained radial halo around point particle
  const glowR = r * (isSelected ? 4.2 : 2.8);
  const glowGrad = ctx.createRadialGradient(proj.x, proj.y, r * 0.15, proj.x, proj.y, glowR);
  glowGrad.addColorStop(0, style.glow);
  glowGrad.addColorStop(1, "rgba(0,0,0,0)");
  ctx.save();
  if (isLabWhite) {
    ctx.globalAlpha = baseAlpha * 0.55;
  }
  ctx.fillStyle = glowGrad;
  ctx.beginPath();
  ctx.arc(proj.x, proj.y, glowR, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // Pure point particle core
  ctx.fillStyle =
    node.kind === "origin"
      ? isLabWhite
        ? "#0f172a"
        : "#ffffff"
      : isLabWhite
        ? style.mid
        : style.core;
  ctx.beginPath();
  ctx.arc(proj.x, proj.y, r, 0, Math.PI * 2);
  ctx.fill();

  // Subtle breathing pulse halo only for authority decision gates
  if (node.kind === "authority") {
    const wavePhase = (timeSec * 0.65) % 1;
    ctx.strokeStyle = style.ring;
    ctx.globalAlpha = baseAlpha * (1 - wavePhase) * 0.55;
    ctx.lineWidth = 0.75;
    ctx.beginPath();
    ctx.arc(proj.x, proj.y, r + wavePhase * 14, 0, Math.PI * 2);
    ctx.stroke();
    ctx.globalAlpha = baseAlpha;
  }

  // Restrained single hairline focus ring when selected or hovered
  if (isSelected || isHovered) {
    ctx.strokeStyle = isSelected
      ? isLabWhite
        ? "rgba(15, 23, 42, 0.8)"
        : "rgba(255, 255, 255, 0.85)"
      : style.ring;
    ctx.lineWidth = isSelected ? 1.1 : 0.75;
    ctx.beginPath();
    ctx.arc(proj.x, proj.y, r + 7, 0, Math.PI * 2);
    ctx.stroke();
  }

  ctx.restore();
}

function boxesOverlap(a: LabelBox, b: LabelBox, margin: number = 4): boolean {
  return !(
    a.x + a.w + margin < b.x ||
    b.x + b.w + margin < a.x ||
    a.y + a.h + margin < b.y ||
    b.y + b.h + margin < a.y
  );
}

function drawAntiOverlapLabels(
  ctx: CanvasRenderingContext2D,
  candidates: LabelCandidate[],
  width: number,
  height: number,
  palette: UniversePalette,
  selectedNodeId: string | null,
  hoveredNodeId: string | null
) {
  const sorted = [...candidates].sort((a, b) => b.priority - a.priority);
  const placed: LabelBox[] = [];
  let ambientCount = 0;
  const maxAmbientLabels = 6;

  ctx.save();
  ctx.textBaseline = "middle";
  ctx.textAlign = "center";

  for (let i = 0; i < sorted.length; i++) {
    const item = sorted[i];
    const isHighlighted =
      item.node.id === selectedNodeId || item.node.id === hoveredNodeId;
    const isCritical = isHighlighted || item.node.kind === "origin";

    if (!isCritical && ambientCount >= maxAmbientLabels) {
      continue;
    }

    const text = getPlanetBadgeLabel(item.node, isHighlighted);
    ctx.font = isHighlighted
      ? '500 12px -apple-system, BlinkMacSystemFont, "PingFang SC", "Inter", sans-serif'
      : '400 11px -apple-system, BlinkMacSystemFont, "PingFang SC", "Inter", sans-serif';
    const textWidth = ctx.measureText(text).width;
    const boxW = Math.ceil(textWidth + 10);
    const boxH = 18;

    const offsets: readonly [number, number][] = [
      [0, item.screenR + 11],
      [0, -item.screenR - 11],
      [item.screenR + boxW / 2 + 8, 0],
      [-(item.screenR + boxW / 2 + 8), 0],
    ];

    let chosenBox: LabelBox | null = null;
    for (let o = 0; o < offsets.length; o++) {
      const [ox, oy] = offsets[o];
      const cx = clamp(item.screenX + ox, boxW / 2 + 12, width - boxW / 2 - 12);
      const cy = clamp(item.screenY + oy, boxH / 2 + 16, height - boxH / 2 - 64);
      const box: LabelBox = {
        x: cx - boxW / 2,
        y: cy - boxH / 2,
        w: boxW,
        h: boxH,
      };
      let collides = false;
      for (let p = 0; p < placed.length; p++) {
        if (boxesOverlap(box, placed[p], 6)) {
          collides = true;
          break;
        }
      }
      if (!collides) {
        chosenBox = box;
        break;
      }
    }

    if (!chosenBox && isCritical) {
      const cx = clamp(item.screenX, boxW / 2 + 12, width - boxW / 2 - 12);
      const cy = clamp(item.screenY + item.screenR + 13, boxH / 2 + 16, height - boxH / 2 - 64);
      chosenBox = { x: cx - boxW / 2, y: cy - boxH / 2, w: boxW, h: boxH };
    }

    if (!chosenBox) continue;
    placed.push(chosenBox);
    if (!isCritical) ambientCount += 1;

    // Borderless floating micro-label
    ctx.globalAlpha = isHighlighted ? 1 : 0.68;
    ctx.fillStyle = isHighlighted ? palette.textPrimary : item.color;
    ctx.fillText(text, chosenBox.x + chosenBox.w / 2, chosenBox.y + chosenBox.h / 2);
  }

  ctx.restore();
}

function drawBackground(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  palette: UniversePalette,
  cam: CameraState,
  fov: number,
  timeSec: number,
  diveWarpFactor: number
) {
  const isLabWhite = palette.theme === "lab-white";
  const bgGrad = ctx.createRadialGradient(
    width * 0.5,
    height * 0.48,
    20,
    width * 0.5,
    height * 0.5,
    Math.max(width, height) * 0.78
  );
  bgGrad.addColorStop(0, palette.backgroundRadialInner);
  bgGrad.addColorStop(0.55, palette.background);
  bgGrad.addColorStop(1, palette.backgroundRadialOuter);
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, width, height);

  // Subtle ambient micro-dust across pure void or pure white canvas
  for (let i = 0; i < STARDUST_FIELD.length; i++) {
    const star = STARDUST_FIELD[i];
    const p = projectPoint(star.pos, cam, width, height, fov);
    if (!p.visible) continue;
    if (p.x < -16 || p.x > width + 16 || p.y < -16 || p.y > height + 16) continue;

    const twinkle = 0.52 + 0.48 * Math.sin(timeSec * 1.4 + star.phase);
    const sz = Math.max(0.7, star.size * p.scale * 1.15);
    ctx.fillStyle = palette.stardust[star.colorIndex];
    ctx.globalAlpha = (isLabWhite ? 0.16 : 0.28) * twinkle;

    if (diveWarpFactor > 0.04) {
      const dx = p.x - width * 0.5;
      const dy = p.y - height * 0.5;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const streak = diveWarpFactor * 30 * (dist / Math.max(width, height));
      ctx.strokeStyle = palette.stardust[star.colorIndex];
      ctx.lineWidth = Math.max(0.8, sz * 0.85);
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(p.x + (dx / dist) * streak, p.y + (dy / dist) * streak);
      ctx.stroke();
    } else {
      ctx.fillRect(p.x, p.y, sz, sz);
    }
  }
  ctx.globalAlpha = 1;
}

function getEdgeColor(edge: UniverseEdge3D, palette: UniversePalette): string {
  if (!edge.active) return palette.edges.inactive;
  switch (edge.kind) {
    case "dependency":
      return palette.edges.dependency;
    case "lineage":
      return palette.edges.lineage;
    case "wormhole":
      return palette.edges.wormhole;
    default:
      return palette.edges.synapse;
  }
}

export const UniverseCanvas3D: React.FC<UniverseCanvas3DProps> = ({
  theme,
  nodes,
  edges,
  bacteria,
  selectedNodeId,
  paused,
  diveNonce,
  onSelectNode,
  onDiveIntoNode,
  onBacteriumInspect,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const [prefersReducedMotion, setPrefersReducedMotion] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [cursorStyle, setCursorStyle] = useState<"grab" | "grabbing" | "pointer">("grab");

  // Mutable refs for 60fps simulation without React re-renders
  const cameraRef = useRef<CameraState>({
    yaw: 0.36,
    pitch: 0.24,
    distance: 560,
    target: { x: 0, y: 0, z: 0 },
    desiredTarget: { x: 0, y: 0, z: 0 },
    desiredDistance: 560,
  });
  const simBacteriaRef = useRef<Map<string, SimBacterium>>(new Map());
  const ripplesRef = useRef<ProbeRipple[]>([]);
  const hitRegionsRef = useRef<HitRegion[]>([]);
  const hoveredRef = useRef<{ kind: "node" | "bacterium"; id: string } | null>(null);
  const pointerDragRef = useRef<{
    active: boolean;
    pointerId: number;
    startX: number;
    startY: number;
    lastX: number;
    lastY: number;
    movedDist: number;
  }>({
    active: false,
    pointerId: -1,
    startX: 0,
    startY: 0,
    lastX: 0,
    lastY: 0,
    movedDist: 0,
  });

  const diveStateRef = useRef<{ nonce: number; progress: number }>({
    nonce: diveNonce,
    progress: 0,
  });
  const lastSceneKeyRef = useRef<string>("");
  const timeSecRef = useRef<number>(0);
  const renderNowRef = useRef<(() => void) | null>(null);

  // Keep latest props available to imperative canvas loop & handlers
  const propsRef = useRef({
    theme,
    nodes,
    edges,
    bacteria,
    selectedNodeId,
    paused,
    onSelectNode,
    onDiveIntoNode,
    onBacteriumInspect,
  });
  propsRef.current = {
    theme,
    nodes,
    edges,
    bacteria,
    selectedNodeId,
    paused,
    onSelectNode,
    onDiveIntoNode,
    onBacteriumInspect,
  };

  // Detect prefers-reduced-motion cleanly in browser environments
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setPrefersReducedMotion(Boolean(mq.matches));
    const onChange = (event: MediaQueryListEvent) => {
      setPrefersReducedMotion(Boolean(event.matches));
    };
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", onChange);
      return () => mq.removeEventListener("change", onChange);
    }
    if (typeof mq.addListener === "function") {
      mq.addListener(onChange);
      return () => mq.removeListener(onChange);
    }
    return undefined;
  }, []);

  // Re-frame camera cleanly when diving or changing scene root
  useEffect(() => {
    const idealDist = computeIdealDistance(nodes);
    const sceneKey = `${nodes[0]?.id ?? "empty"}:${nodes.length === 1 ? "single" : "multi"}`;
    const didDive = diveNonce !== diveStateRef.current.nonce;

    if (didDive) {
      diveStateRef.current = { nonce: diveNonce, progress: 1 };
      cameraRef.current.distance = idealDist * 1.55;
      cameraRef.current.desiredDistance = idealDist;
      cameraRef.current.desiredTarget = { x: 0, y: 0, z: 0 };
      // Clear lingering trails from previous layer on depth transition
      simBacteriaRef.current.forEach((b) => {
        b.trail = [];
      });
      ripplesRef.current = [];
    } else if (lastSceneKeyRef.current !== sceneKey) {
      cameraRef.current.desiredDistance = idealDist;
      cameraRef.current.desiredTarget = { x: 0, y: 0, z: 0 };
      if (!lastSceneKeyRef.current) {
        cameraRef.current.distance = idealDist;
      }
    }
    lastSceneKeyRef.current = sceneKey;
  }, [nodes, diveNonce]);

  // Synchronize incoming bacteria props into live 3D simulation entities
  useEffect(() => {
    const map = simBacteriaRef.current;
    const activeIds = new Set<string>();

    for (let i = 0; i < bacteria.length; i++) {
      const src = bacteria[i];
      activeIds.add(src.id);
      const existing = map.get(src.id);

      if (!existing) {
        const initVx = src.velocity.x || (i % 2 === 0 ? 22 : -22);
        const initVy = src.velocity.y || 10;
        const initVz = src.velocity.z || 18;
        map.set(src.id, {
          id: src.id,
          name: src.name,
          mood: src.mood,
          hue: src.hue || "#38bdf8",
          isBaby: Boolean(src.isBaby),
          thought: src.thought,
          nextHint: src.nextHint,
          pos: { ...src.position },
          vel: { x: initVx, y: initVy, z: initVz },
          trail: src.trail.map((pt) => ({ ...pt })),
          targetNodeId: src.targetNodeId,
          phase: "cruise",
          phaseTimer: 2.2 + (i % 3) * 0.7,
          dashCooldown: 1.8 + (i % 4) * 0.6,
          rippleAccum: 0,
          orbitAngle: i * 1.7,
          orbitTilt: ((i % 3) - 1) * 0.45,
          swirlSign: i % 2 === 0 ? 1 : -1,
          animFrame: i * 0.9,
          facingLeft: initVx < 0,
        });
      } else {
        existing.name = src.name;
        existing.mood = src.mood;
        existing.hue = src.hue || existing.hue;
        existing.isBaby = Boolean(src.isBaby);
        existing.thought = src.thought;
        existing.nextHint = src.nextHint;
        if (src.targetNodeId && src.targetNodeId !== existing.targetNodeId) {
          existing.targetNodeId = src.targetNodeId;
          existing.phase = "dash";
          existing.phaseTimer = 0.85;
        }
        // Snap gently if teleported across layers
        const distJump = Math.hypot(
          src.position.x - existing.pos.x,
          src.position.y - existing.pos.y,
          src.position.z - existing.pos.z
        );
        if (distJump > 520) {
          existing.pos = { ...src.position };
          existing.trail = [];
        }
      }
    }

    for (const key of map.keys()) {
      if (!activeIds.has(key)) {
        map.delete(key);
      }
    }
  }, [bacteria]);

  // Attach non-passive wheel zoom listener
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;

    const handleWheel = (event: WheelEvent) => {
      event.preventDefault();
      const cam = cameraRef.current;
      const factor = 1 + clamp(event.deltaY, -160, 160) * 0.0014;
      cam.desiredDistance = clamp(cam.desiredDistance * factor, 210, 1800);
      cam.distance = clamp(cam.distance * (1 + clamp(event.deltaY, -160, 160) * 0.0008), 210, 1800);
      if (propsRef.current.paused || prefersReducedMotion) {
        renderNowRef.current?.();
      }
    };

    canvas.addEventListener("wheel", handleWheel, { passive: false });
    return () => {
      canvas.removeEventListener("wheel", handleWheel);
    };
  }, [prefersReducedMotion]);

  // Main HiDPI render + autonomous 3D simulation loop
  useEffect(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return undefined;

    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d");
    } catch {
      ctx = null;
    }
    if (!ctx) return undefined;

    let width = Math.max(300, container.clientWidth || 800);
    let height = Math.max(220, container.clientHeight || 600);

    const resizeCanvas = () => {
      const rect = container.getBoundingClientRect();
      width = Math.max(240, rect.width || container.clientWidth || 800);
      height = Math.max(200, rect.height || container.clientHeight || 600);
      const dpr =
        typeof window !== "undefined" ? clamp(window.devicePixelRatio || 1, 1, 2.5) : 1;
      const targetW = Math.round(width * dpr);
      const targetH = Math.round(height * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    resizeCanvas();

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => {
        resizeCanvas();
        if (propsRef.current.paused || prefersReducedMotion) {
          renderSingleFrame(0);
        }
      });
      resizeObserver.observe(container);
    } else if (typeof window !== "undefined") {
      window.addEventListener("resize", resizeCanvas);
    }

    const stepSimulation = (dt: number) => {
      const { nodes: curNodes } = propsRef.current;
      const cam = cameraRef.current;
      const palette = getUniversePalette(propsRef.current.theme);

      // Gentle ambient camera drift only when idle & not hovering a node
      if (!pointerDragRef.current.active && !hoveredRef.current) {
        cam.yaw += dt * 0.055;
      }

      // Smooth camera interpolation & dive warp decay
      cam.distance += (cam.desiredDistance - cam.distance) * Math.min(1, dt * 6.5);
      cam.target.x += (cam.desiredTarget.x - cam.target.x) * Math.min(1, dt * 6);
      cam.target.y += (cam.desiredTarget.y - cam.target.y) * Math.min(1, dt * 6);
      cam.target.z += (cam.desiredTarget.z - cam.target.z) * Math.min(1, dt * 6);

      if (diveStateRef.current.progress > 0) {
        diveStateRef.current.progress = Math.max(0, diveStateRef.current.progress - dt * 1.9);
      }

      const nodeById = new Map<string, UniverseNode3D>();
      for (let i = 0; i < curNodes.length; i++) {
        nodeById.set(curNodes[i].id, curNodes[i]);
      }

      // Update autonomous 3D bacteria
      const simMap = simBacteriaRef.current;
      let idx = 0;
      simMap.forEach((b) => {
        idx += 1;
        b.orbitAngle += dt * (b.phase === "sniff" ? 1.55 : 0.75);
        b.phaseTimer -= dt;
        b.dashCooldown -= dt;

        // Ensure valid target node
        let targetNode = b.targetNodeId ? nodeById.get(b.targetNodeId) : undefined;
        if (!targetNode && curNodes.length > 0) {
          targetNode = curNodes[idx % curNodes.length];
          b.targetNodeId = targetNode.id;
        }

        // Compute 3D aim point: either orbiting planet surface or scouting excursion
        let aim: Vec3;
        if (targetNode) {
          const isSingleOriginExcursion =
            curNodes.length <= 1 && b.phase !== "sniff" && Math.sin(timeSecRef.current * 0.65 + idx) > 0.05;
          if (isSingleOriginExcursion) {
            const loopT = timeSecRef.current * 0.8 + idx * 1.5;
            aim = {
              x: Math.cos(loopT) * 145,
              y: Math.sin(loopT * 1.35) * 68,
              z: Math.sin(loopT * 0.85) * 145,
            };
          } else {
            const orbitR = b.isBaby ? 22 : 30;
            aim = {
              x: targetNode.position.x + Math.cos(b.orbitAngle) * orbitR,
              y:
                targetNode.position.y +
                Math.sin(b.orbitAngle * 1.2 + b.orbitTilt) * orbitR * 0.48,
              z: targetNode.position.z + Math.sin(b.orbitAngle) * orbitR,
            };
          }
        } else {
          const t = timeSecRef.current * 0.7 + idx;
          aim = { x: Math.cos(t) * 120, y: Math.sin(t * 1.4) * 55, z: Math.sin(t) * 120 };
        }

        const dx = aim.x - b.pos.x;
        const dy = aim.y - b.pos.y;
        const dz = aim.z - b.pos.z;
        const dist = Math.hypot(dx, dy, dz);

        if (b.phase !== "sniff" && dist < 24 && targetNode) {
          b.phase = "sniff";
          b.phaseTimer = 1.65;
          b.rippleAccum = 0.5;
        } else if (b.phase === "sniff" && b.phaseTimer <= 0) {
          // Retarget to another planet periodically
          if (curNodes.length > 1) {
            const candidates = curNodes.filter((n) => n.id !== b.targetNodeId);
            const nextNode =
              candidates[Math.floor((timeSecRef.current * 10 + idx * 3) % candidates.length)] ??
              curNodes[0];
            b.targetNodeId = nextNode.id;
          }
          b.swirlSign = b.swirlSign === 1 ? -1 : 1;
          b.phase = b.dashCooldown <= 0 ? "dash" : "cruise";
          b.phaseTimer = b.phase === "dash" ? 0.78 : 3.2;
          if (b.phase === "dash") b.dashCooldown = 3.2;
        } else if (b.phase === "dash" && b.phaseTimer <= 0) {
          b.phase = "cruise";
          b.phaseTimer = 2.8;
        } else if (b.phase === "cruise" && b.phaseTimer <= 0 && curNodes.length > 1) {
          const candidates = curNodes.filter((n) => n.id !== b.targetNodeId);
          if (candidates.length > 0) {
            b.targetNodeId =
              candidates[Math.floor((timeSecRef.current * 7 + idx) % candidates.length)].id;
          }
          b.phase = "dash";
          b.phaseTimer = 0.75;
        }

        // Physical acceleration + tangential curve swirl
        const accelStrength =
          b.phase === "dash" ? 410 : b.phase === "sniff" ? 130 : 240;
        const invDist = dist > 0.001 ? 1 / dist : 0;
        const dirX = dx * invDist;
        const dirY = dy * invDist;
        const dirZ = dz * invDist;

        // Tangential curve vector produces graceful curved steering arcs
        const swirl = b.phase === "sniff" ? 28 : 95;
        const swirlX = -dirZ * b.swirlSign * swirl;
        const swirlZ = dirX * b.swirlSign * swirl;

        b.vel.x += (dirX * accelStrength + swirlX) * dt;
        b.vel.y += (dirY * accelStrength + Math.sin(timeSecRef.current * 2.4 + idx) * 24) * dt;
        b.vel.z += (dirZ * accelStrength + swirlZ) * dt;

        // Smooth physical inertia damping
        const damping = Math.pow(b.phase === "sniff" ? 0.86 : 0.93, dt * 60);
        b.vel.x *= damping;
        b.vel.y *= damping;
        b.vel.z *= damping;

        const maxSpeed = b.phase === "dash" ? 235 : b.phase === "sniff" ? 72 : 148;
        const speed = Math.hypot(b.vel.x, b.vel.y, b.vel.z);
        if (speed > maxSpeed) {
          const s = maxSpeed / speed;
          b.vel.x *= s;
          b.vel.y *= s;
          b.vel.z *= s;
        }

        b.pos.x += b.vel.x * dt;
        b.pos.y += b.vel.y * dt;
        b.pos.z += b.vel.z * dt;

        // Record glowing trail sample
        const lastTrail = b.trail[b.trail.length - 1];
        if (
          !lastTrail ||
          Math.hypot(b.pos.x - lastTrail.x, b.pos.y - lastTrail.y, b.pos.z - lastTrail.z) > 7
        ) {
          b.trail.push({ x: b.pos.x, y: b.pos.y, z: b.pos.z });
          if (b.trail.length > 18) {
            b.trail.shift();
          }
        }

        // Emit probe ripples while sniffing
        if (b.phase === "sniff") {
          b.rippleAccum += dt;
          if (b.rippleAccum >= 0.45) {
            b.rippleAccum = 0;
            const targetStyle = targetNode ? palette.planets[targetNode.kind] : null;
            ripplesRef.current.push({
              pos: { ...b.pos },
              color: targetStyle?.ring ?? b.hue,
              age: 0,
              maxAge: 1.15,
              maxRadius: targetNode ? Math.max(26, targetNode.radius * 1.35) : 34,
            });
          }
        }

        // Advance walk/swim cycle proportional to movement speed
        b.animFrame += dt * (4.5 + (speed / 150) * 6.5);

        const camVx = projectHorizontalVelocity(b.vel, cam.yaw);
        if (Math.abs(camVx) > 2.5) {
          b.facingLeft = camVx < 0;
        }
      });

      // Advance probe ripples
      const nextRipples: ProbeRipple[] = [];
      for (let i = 0; i < ripplesRef.current.length; i++) {
        const rp = ripplesRef.current[i];
        rp.age += dt;
        if (rp.age < rp.maxAge) {
          nextRipples.push(rp);
        }
      }
      ripplesRef.current = nextRipples;
    };

    const renderSingleFrame = (dt: number) => {
      if (dt > 0) {
        timeSecRef.current += dt;
        stepSimulation(dt);
      }

      const {
        theme: curTheme,
        nodes: curNodes,
        edges: curEdges,
        selectedNodeId: curSelectedId,
      } = propsRef.current;

      const palette = getUniversePalette(curTheme);
      const cam = cameraRef.current;
      const diveWarp = diveStateRef.current.progress;
      const fov = Math.min(width, height) * (0.96 + diveWarp * 0.24);
      const timeSec = timeSecRef.current;

      drawBackground(ctx!, width, height, palette, cam, fov, timeSec, diveWarp);

      const projectedNodes = new Map<string, ProjectedPoint>();
      for (let i = 0; i < curNodes.length; i++) {
        const node = curNodes[i];
        projectedNodes.set(node.id, projectPoint(node.position, cam, width, height, fov));
      }

      // Draw 3D synapse/dependency/lineage/wormhole edges
      for (let i = 0; i < curEdges.length; i++) {
        const edge = curEdges[i];
        const pFrom = projectedNodes.get(edge.from);
        const pTo = projectedNodes.get(edge.to);
        if (!pFrom || !pTo || !pFrom.visible || !pTo.visible) continue;

        const edgeColor = getEdgeColor(edge, palette);
        const mx = (pFrom.x + pTo.x) * 0.5;
        const my = (pFrom.y + pTo.y) * 0.5;
        const dx = pTo.x - pFrom.x;
        const dy = pTo.y - pFrom.y;
        const len = Math.max(1, Math.hypot(dx, dy));
        const arcOffset = Math.min(28, len * 0.09) * (i % 2 === 0 ? 1 : -1);
        const ctrlX = mx - (dy / len) * arcOffset;
        const ctrlY = my + (dx / len) * arcOffset;

        ctx!.save();
        ctx!.strokeStyle = edgeColor;
        ctx!.lineWidth = edge.active ? 0.95 : 0.55;
        if (edge.kind === "wormhole" || edge.kind === "lineage") {
          if (typeof ctx!.setLineDash === "function") {
            ctx!.setLineDash([4, 6]);
          }
        }
        ctx!.beginPath();
        ctx!.moveTo(pFrom.x, pFrom.y);
        ctx!.quadraticCurveTo(ctrlX, ctrlY, pTo.x, pTo.y);
        ctx!.stroke();

        // Active pulse packet traveling along the quadratic curve
        if (edge.active) {
          const t = (timeSec * 0.48 + i * 0.23) % 1;
          const inv = 1 - t;
          const px = inv * inv * pFrom.x + 2 * inv * t * ctrlX + t * t * pTo.x;
          const py = inv * inv * pFrom.y + 2 * inv * t * ctrlY + t * t * pTo.y;
          ctx!.fillStyle = curTheme === "lab-white" ? "#0f172a" : "#ffffff";
          ctx!.beginPath();
          ctx!.arc(px, py, 1.5, 0, Math.PI * 2);
          ctx!.fill();
        }
        ctx!.restore();
      }

      // Draw expanding probe ripples
      for (let i = 0; i < ripplesRef.current.length; i++) {
        const rp = ripplesRef.current[i];
        const proj = projectPoint(rp.pos, cam, width, height, fov);
        if (!proj.visible) continue;
        const frac = rp.age / rp.maxAge;
        const r = clamp(rp.maxRadius * frac * proj.scale, 4, 100);
        ctx!.save();
        ctx!.strokeStyle = rp.color;
        ctx!.globalAlpha = (1 - frac) * 0.42;
        ctx!.lineWidth = 0.9;
        ctx!.beginPath();
        ctx!.arc(proj.x, proj.y, r, 0, Math.PI * 2);
        ctx!.stroke();
        ctx!.restore();
      }

      // Depth-sort planets and bacteria together via painter's algorithm
      type RenderItem =
        | { kind: "node"; node: UniverseNode3D; proj: ProjectedPoint }
        | { kind: "bacterium"; sim: SimBacterium; proj: ProjectedPoint };

      const renderList: RenderItem[] = [];
      for (let i = 0; i < curNodes.length; i++) {
        const node = curNodes[i];
        const proj = projectedNodes.get(node.id);
        if (proj && proj.visible) {
          renderList.push({ kind: "node", node, proj });
        }
      }

      simBacteriaRef.current.forEach((sim) => {
        const proj = projectPoint(sim.pos, cam, width, height, fov);
        if (proj.visible) {
          renderList.push({ kind: "bacterium", sim, proj });
        }
      });

      // Furthest first (descending camZ)
      renderList.sort((a, b) => b.proj.z - a.proj.z);

      const newHitRegions: HitRegion[] = [];
      const labelCandidates: LabelCandidate[] = [];

      for (let i = 0; i < renderList.length; i++) {
        const item = renderList[i];
        if (item.kind === "node") {
          const { node, proj } = item;
          const isSelected = node.id === curSelectedId;
          const isHovered =
            hoveredRef.current?.kind === "node" && hoveredRef.current.id === node.id;
          drawPointParticleVisual(
            ctx!,
            node,
            proj,
            palette,
            timeSec,
            isSelected,
            isHovered
          );

          const basePointR = node.kind === "origin" ? 5.2 : 3.6;
          const screenR = clamp(basePointR * proj.scale, 2.2, 7.5);
          newHitRegions.push({
            kind: "node",
            id: node.id,
            x: proj.x,
            y: proj.y,
            radius: Math.max(18, screenR + 14),
            camZ: proj.z,
          });

          const style = palette.planets[node.kind] ?? palette.planets.data;
          const priority = isSelected
            ? 1000
            : isHovered
              ? 900
              : node.kind === "origin" || node.kind === "redline" || node.kind === "authority"
                ? 550
                : 450 - proj.z * 0.08 + screenR * 0.5;

          labelCandidates.push({
            node,
            screenX: proj.x,
            screenY: proj.y,
            screenR,
            camZ: proj.z,
            priority,
            color: style.labelColor,
          });
        } else {
          const { sim, proj } = item;

          // Draw gossamer locomotion trail ribbon
          if (sim.trail.length > 1) {
            ctx!.save();
            for (let t = 1; t < sim.trail.length; t++) {
              const p0 = projectPoint(sim.trail[t - 1], cam, width, height, fov);
              const p1 = projectPoint(sim.trail[t], cam, width, height, fov);
              if (!p0.visible || !p1.visible) continue;
              const alpha = (t / sim.trail.length) * (curTheme === "lab-white" ? 0.28 : 0.42);
              ctx!.strokeStyle = sim.hue;
              ctx!.globalAlpha = alpha;
              ctx!.lineWidth = Math.max(0.7, (t / sim.trail.length) * (sim.isBaby ? 1.4 : 1.8) * proj.scale);
              ctx!.beginPath();
              ctx!.moveTo(p0.x, p0.y);
              ctx!.lineTo(p1.x, p1.y);
              ctx!.stroke();
            }
            ctx!.restore();
          }

          const spriteScale = clamp(proj.scale * 0.82, 0.52, 1.32);
          drawPixelBacterium(
            ctx!,
            proj.x,
            proj.y,
            spriteScale,
            Math.floor(sim.animFrame),
            sim.mood,
            sim.facingLeft,
            curTheme,
            sim.hue,
            sim.isBaby
          );

          const isHoveredBact =
            hoveredRef.current?.kind === "bacterium" && hoveredRef.current.id === sim.id;
          if (isHoveredBact) {
            ctx!.save();
            ctx!.font = '600 11px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif';
            ctx!.textAlign = "center";
            ctx!.fillStyle = palette.textPrimary;
            ctx!.fillText(sim.name, proj.x, proj.y + 24 * spriteScale);
            ctx!.restore();
          }

          newHitRegions.push({
            kind: "bacterium",
            id: sim.id,
            x: proj.x,
            y: proj.y,
            radius: Math.max(20, 18 * spriteScale),
            camZ: proj.z,
          });
        }
      }

      hitRegionsRef.current = newHitRegions;
      drawAntiOverlapLabels(
        ctx!,
        labelCandidates,
        width,
        height,
        palette,
        curSelectedId,
        hoveredRef.current?.kind === "node" ? hoveredRef.current.id : null
      );
    };

    // Draw initial crisp frame immediately
    renderNowRef.current = () => renderSingleFrame(0);
    renderSingleFrame(0);

    if (paused || prefersReducedMotion) {
      return () => {
        renderNowRef.current = null;
        if (resizeObserver) resizeObserver.disconnect();
        else if (typeof window !== "undefined") {
          window.removeEventListener("resize", resizeCanvas);
        }
      };
    }

    let rafId = 0;
    let lastTs = 0;

    const tick = (ts: number) => {
      const dt = lastTs === 0 ? 0.016 : clamp((ts - lastTs) / 1000, 0.001, 0.05);
      lastTs = ts;
      renderSingleFrame(dt);
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(rafId);
      renderNowRef.current = null;
      if (resizeObserver) resizeObserver.disconnect();
      else if (typeof window !== "undefined") {
        window.removeEventListener("resize", resizeCanvas);
      }
    };
  }, [theme, nodes, edges, bacteria, selectedNodeId, paused, prefersReducedMotion, diveNonce]);

  const hitTestAtClientPoint = (clientX: number, clientY: number): HitRegion | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;

    // HitRegions are ordered furthest-first; iterate backwards to pick closest front-most object
    const regions = hitRegionsRef.current;
    for (let i = regions.length - 1; i >= 0; i--) {
      const reg = regions[i];
      if (Math.hypot(x - reg.x, y - reg.y) <= reg.radius) {
        return reg;
      }
    }
    return null;
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (event.button !== 0) return;
    pointerDragRef.current = {
      active: true,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      lastX: event.clientX,
      lastY: event.clientY,
      movedDist: 0,
    };
    setIsDragging(true);
    setCursorStyle("grabbing");
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      // Ignore synthetic event environments lacking pointer capture
    }
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = pointerDragRef.current;
    if (drag.active && drag.pointerId === event.pointerId) {
      const dx = event.clientX - drag.lastX;
      const dy = event.clientY - drag.lastY;
      drag.lastX = event.clientX;
      drag.lastY = event.clientY;
      drag.movedDist += Math.hypot(dx, dy);

      cameraRef.current.yaw += dx * 0.0068;
      cameraRef.current.pitch = clamp(cameraRef.current.pitch + dy * 0.0062, -1.25, 1.25);
      if (paused || prefersReducedMotion) {
        renderNowRef.current?.();
      }
      return;
    }

    const hit = hitTestAtClientPoint(event.clientX, event.clientY);
    const prevHover = hoveredRef.current;
    hoveredRef.current = hit ? { kind: hit.kind, id: hit.id } : null;
    setCursorStyle(hit ? "pointer" : "grab");
    if (
      (paused || prefersReducedMotion) &&
      (prevHover?.id !== hoveredRef.current?.id || prevHover?.kind !== hoveredRef.current?.kind)
    ) {
      renderNowRef.current?.();
    }
  };

  const handlePointerLeave = () => {
    if (!pointerDragRef.current.active && hoveredRef.current) {
      hoveredRef.current = null;
      setCursorStyle("grab");
      if (paused || prefersReducedMotion) {
        renderNowRef.current?.();
      }
    }
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = pointerDragRef.current;
    if (drag.active && drag.pointerId === event.pointerId) {
      const totalMoved = drag.movedDist;
      drag.active = false;
      drag.pointerId = -1;
      setIsDragging(false);

      try {
        if (event.currentTarget.hasPointerCapture(event.pointerId)) {
          event.currentTarget.releasePointerCapture(event.pointerId);
        }
      } catch {
        // Ignore synthetic test environments
      }

      if (totalMoved < 6) {
        const hit = hitTestAtClientPoint(event.clientX, event.clientY);
        if (!hit) {
          onSelectNode(null);
          setCursorStyle("grab");
          return;
        }
        if (hit.kind === "bacterium") {
          const sim = simBacteriaRef.current.get(hit.id);
          const propBact = bacteria.find((b) => b.id === hit.id);
          if (onBacteriumInspect && (sim || propBact)) {
            onBacteriumInspect({
              id: sim?.id ?? propBact!.id,
              name: sim?.name ?? propBact!.name,
              position: sim ? { ...sim.pos } : propBact!.position,
              velocity: sim ? { ...sim.vel } : propBact!.velocity,
              targetNodeId: sim?.targetNodeId ?? propBact?.targetNodeId ?? null,
              mood: sim?.mood ?? propBact!.mood,
              hue: sim?.hue ?? propBact!.hue,
              isBaby: sim?.isBaby ?? propBact?.isBaby,
              trail: sim ? sim.trail.map((pt) => ({ ...pt })) : propBact!.trail,
              thought: sim?.thought ?? propBact!.thought,
              nextHint: sim?.nextHint ?? propBact!.nextHint,
            });
          }
        } else if (hit.kind === "node") {
          const found = nodes.find((n) => n.id === hit.id) ?? null;
          onSelectNode(found);
        }
      }
      const afterHit = hitTestAtClientPoint(event.clientX, event.clientY);
      setCursorStyle(afterHit ? "pointer" : "grab");
    }
  };

  const handleDoubleClick = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const hit = hitTestAtClientPoint(event.clientX, event.clientY);
    if (hit && hit.kind === "node") {
      const found = nodes.find((n) => n.id === hit.id);
      if (found) {
        onDiveIntoNode(found);
      }
    }
  };

  const palette = getUniversePalette(theme);

  return (
    <div
      ref={containerRef}
      role="region"
      aria-label="3D 细菌宇宙画布"
      data-theme={theme}
      className="relative w-full h-full overflow-hidden select-none"
      style={{ backgroundColor: palette.background }}
    >
      <canvas
        ref={canvasRef}
        className="block w-full h-full"
        style={{
          touchAction: "none",
          cursor: isDragging ? "grabbing" : cursorStyle,
        }}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onPointerLeave={handlePointerLeave}
        onDoubleClick={handleDoubleClick}
      />
    </div>
  );
};
