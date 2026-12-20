// Parametric 3D frame built from catalogue facts: shape, rim type, material, colour, lens width, bridge,
// temple length. It is an ILLUSTRATION, not a scan of the product: lens height is not in the data, so it is
// drawn from a fixed per-shape ratio, and missing dimensions fall back to labelled defaults.
import { useMemo, useRef } from "react";
import { Canvas, useFrame } from "@react-three/fiber";
import { ContactShadows, Html, OrbitControls } from "@react-three/drei";
import * as THREE from "three";

export const DEFAULT_DIMS = { lens: 50, bridge: 19, temple: 145 };
const S = 0.01; // 1 mm -> 0.01 scene units
const HEIGHT_RATIO = { round: 0.92, oval: 0.7, rectangle: 0.6, square: 0.84, cat_eye: 0.68, aviator: 0.88,
  geometric: 0.82, clubmaster: 0.7 };

export const COLOURS = {
  black: "#141414", matte_black: "#232323", black_gold: "#1a1a1a", blaze: "#c8502a", blue: "#1f4fa8",
  midnight_blue: "#16234a", brown: "#5a3720", light_brown: "#8a5a35", milky_brown: "#9b7656", brown_demi: "#4f2e1a",
  brown_transparent: "#7a4a2a", demi: "#5b3418", tortoise: "#5b3418", copper: "#b06a3b", crystal: "#e8eef2",
  crystal_transparent: "#e8eef2", transparent: "#e6ecef", clear: "#e6ecef", dark_grey: "#3b3d40", grey: "#6f7378",
  light_grey: "#a9adb2", dark_gunmetal: "#33373b", gunmetal: "#53585d", gold: "#d4a93c", rose_gold: "#d99c84",
  rose: "#d98b9a", pink: "#e48fb0", shiny_transparent_pink: "#f2b8cc", silver: "#c7cbd0", green: "#2f6b45",
  orange: "#e07a2c", purple: "#6b3fa0", violet: "#7d55c7", red: "#b3242a", white: "#f4f4f4", yellow: "#e6c32e",
};
export const LENS_TINTS = { clear: "#ffffff", grey: "#3a3a3a", brown: "#6b4423", blue: "#2a4f8f", green: "#2f5d3a" };

const METALS = new Set(["metal", "stainless_steel", "titanium", "wire"]);
const isTransparent = (c) => /transparent|crystal|clear/.test(c || "");
const isTortoise = (c) => /tortoise|demi/.test(c || "");

function outline(shape, w, h, n = 96) {
  const pts = [];
  for (let i = 0; i < n; i++) {
    const t = (i / n) * Math.PI * 2;
    const c = Math.cos(t), s = Math.sin(t);
    let x, y;
    if (shape === "rectangle" || shape === "square" || shape === "clubmaster") {
      const p = shape === "square" ? 4.5 : 4; // superellipse
      x = Math.sign(c) * Math.abs(c) ** (2 / p) * w / 2;
      y = Math.sign(s) * Math.abs(s) ** (2 / p) * h / 2;
    } else if (shape === "geometric") {
      // hexagon: walk the 6 straight edges in order (vertices at 0°, 60°, ... so the sides are flat top/bottom)
      const u = (i / n) * 6, k = Math.floor(u), f = u - k;
      const a = (k * Math.PI) / 3, b = ((k + 1) * Math.PI) / 3;
      x = (Math.cos(a) * (1 - f) + Math.cos(b) * f) * w / 2;
      y = (Math.sin(a) * (1 - f) + Math.sin(b) * f) * h / 2;
    } else {
      x = c * w / 2;
      y = s * h / 2;
    }
    if (shape === "cat_eye" && y > 0 && x > 0) y += (x / (w / 2)) ** 2 * h * 0.22; // lifted outer corner
    if (shape === "cat_eye" && x > 0) x += Math.max(0, y) / h * w * 0.08;
    if (shape === "aviator" && y < 0) y *= 1 + 0.25 * Math.max(0, -x / (w / 2)); // teardrop toward the nose
    if (shape === "aviator" && y > 0) y *= 0.75;
    pts.push(new THREE.Vector2(x, y));
  }
  return pts;
}

function grow(pts, d) {
  return pts.map((p) => {
    const len = p.length() || 1;
    return new THREE.Vector2(p.x * (1 + d / len), p.y * (1 + d / len));
  });
}

function tortoiseTexture(base) {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = base;
  g.fillRect(0, 0, 256, 256);
  let seed = 7;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  g.filter = "blur(4px)";
  for (let i = 0; i < 70; i++) {
    g.fillStyle = ["#2a1608", "#7a4a20", "#a8743a", "#1b0d05"][i % 4];
    g.globalAlpha = 0.25 + rnd() * 0.35;
    g.beginPath();
    g.ellipse(rnd() * 256, rnd() * 256, 8 + rnd() * 26, 3 + rnd() * 8, 0.4 + rnd() * 0.4, 0, Math.PI * 2);
    g.fill();
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(3, 3);
  return t;
}

function useFrameMaterial(colour, material) {
  return useMemo(() => {
    const metal = METALS.has(material);
    const base = COLOURS[colour] || "#333";
    const m = new THREE.MeshPhysicalMaterial({
      color: isTortoise(colour) ? "#ffffff" : base,
      map: isTortoise(colour) ? tortoiseTexture(base) : null,
      metalness: metal ? 0.95 : 0.05,
      roughness: metal ? 0.22 : /tr90|ultem|non_metal|polycarbonate/.test(material || "") ? 0.55 : 0.28,
      clearcoat: metal ? 0 : 1,
      clearcoatRoughness: 0.15,
      transparent: isTransparent(colour),
      opacity: isTransparent(colour) ? 0.55 : 1,
    });
    return m;
  }, [colour, material]);
}

function Rim({ pts, frameType, metal, mat }) {
  const geo = useMemo(() => {
    if (frameType === "rimless") return null;
    const half = frameType === "half_rim";
    if (metal || half) {
      const ordered = half ? pts.filter((p) => p.y > 0).sort((a, b) => a.x - b.x) : pts;
      const curve = new THREE.CatmullRomCurve3(ordered.map((p) => new THREE.Vector3(p.x, p.y, 0)), !half);
      return new THREE.TubeGeometry(curve, 160, half ? 0.022 : 0.012, 10, !half);
    }
    const shape = new THREE.Shape(grow(pts, 0.045));
    shape.holes.push(new THREE.Path(pts));
    const g = new THREE.ExtrudeGeometry(shape, { depth: 0.05, bevelEnabled: true, bevelSize: 0.012, bevelThickness: 0.012, bevelSegments: 3 });
    g.translate(0, 0, -0.025);
    return g;
  }, [pts, frameType, metal]);
  return geo ? <mesh geometry={geo} material={mat} castShadow /> : null;
}

function Lens({ pts, tint }) {
  const geo = useMemo(() => new THREE.ShapeGeometry(new THREE.Shape(pts), 48), [pts]);
  return (
    <mesh geometry={geo}>
      <meshPhysicalMaterial color={LENS_TINTS[tint] || "#fff"} transparent opacity={tint === "clear" ? 0.12 : 0.55}
        roughness={0.05} metalness={0.1} clearcoat={1} side={THREE.DoubleSide} />
    </mesh>
  );
}

function Temple({ side, x, y, length, mat, fold }) {
  const ref = useRef();
  const geo = useMemo(() => {
    const L = length * S;
    const curve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, -L * 0.7), new THREE.Vector3(0, -0.06, -L * 0.88),
      new THREE.Vector3(0, -0.2, -L),
    ]);
    return new THREE.TubeGeometry(curve, 48, 0.018, 8, false);
  }, [length]);
  useFrame(() => {
    if (!ref.current) return;
    // Fold inwards behind the lenses (toward the centre line). The two arms use slightly different angles
    // so they rest one behind the other, as real temples do, instead of passing through each other.
    const target = fold ? side * (side > 0 ? 1.5 : 1.38) : 0;
    ref.current.rotation.y += (target - ref.current.rotation.y) * 0.12;
  });
  return (
    <group ref={ref} position={[x, y, -0.02]}>
      <mesh geometry={geo} material={mat} castShadow />
    </group>
  );
}

function Glasses({ frame, colour, tint, fold, showDims }) {
  const lensW = (frame.lens_width_mm || DEFAULT_DIMS.lens) * S;
  const bridge = (frame.bridge_mm || DEFAULT_DIMS.bridge) * S;
  const temple = frame.temple_length_mm || DEFAULT_DIMS.temple;
  const lensH = lensW * (HEIGHT_RATIO[frame.shape] || 0.75);
  const pts = useMemo(() => outline(frame.shape, lensW, lensH), [frame.shape, lensW, lensH]);
  const metal = METALS.has(frame.material);
  const mat = useFrameMaterial(colour, frame.material);
  const cx = bridge / 2 + lensW / 2;
  const outerX = cx + lensW / 2 + (frame.frame_type === "full_rim" && !metal ? 0.045 : 0.015);
  const topY = lensH * 0.22;
  const group = useRef();
  const bridgeGeo = useMemo(() => {
    const y = lensH * 0.18;
    const curve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-bridge / 2 - 0.01, y, 0), new THREE.Vector3(0, y + 0.05, 0.01), new THREE.Vector3(bridge / 2 + 0.01, y, 0),
    ]);
    return new THREE.TubeGeometry(curve, 24, metal ? 0.012 : 0.025, 8, false);
  }, [bridge, lensH, metal]);
  const browGeo = useMemo(() => {
    if (frame.shape !== "clubmaster" && frame.shape !== "aviator") return null;
    const y = lensH / 2 + 0.02;
    const curve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-outerX, y - 0.03, 0), new THREE.Vector3(0, y + 0.01, 0.01), new THREE.Vector3(outerX, y - 0.03, 0)]);
    return new THREE.TubeGeometry(curve, 48, frame.shape === "clubmaster" ? 0.03 : 0.01, 8, false);
  }, [frame.shape, lensH, outerX]);

  return (
    <group ref={group} position={[0, 0.05, 0]}>
      {[-1, 1].map((sd) => (
        <group key={sd} position={[sd * cx, 0, 0]} scale={[sd === -1 ? -1 : 1, 1, 1]}>
          <Lens pts={pts} tint={tint} />
          <Rim pts={pts} frameType={frame.frame_type} metal={metal} mat={mat} />
          {metal && (
            <mesh position={[-lensW / 2 + 0.03, -lensH * 0.12, 0.06]}>
              <sphereGeometry args={[0.025, 16, 16]} />
              <meshPhysicalMaterial color="#e8eef2" transparent opacity={0.6} roughness={0.1} />
            </mesh>
          )}
        </group>
      ))}
      <mesh geometry={bridgeGeo} material={mat} castShadow />
      {browGeo && <mesh geometry={browGeo} material={mat} castShadow />}
      {[-1, 1].map((sd) => (
        <group key={"h" + sd}>
          <mesh position={[sd * outerX, topY, -0.01]} material={mat}>
            <boxGeometry args={[0.05, 0.05, 0.06]} />
          </mesh>
          <Temple side={sd} x={sd * outerX} y={topY} length={temple} mat={mat} fold={fold} />
        </group>
      ))}
      {showDims && (
        <>
          <Html position={[cx, -lensH / 2 - 0.08, 0]} center className="dim-label">
            lens {frame.lens_width_mm ?? `${DEFAULT_DIMS.lens}*`} mm
          </Html>
          <Html position={[0, lensH / 2 + 0.12, 0]} center className="dim-label">
            bridge {frame.bridge_mm ?? `${DEFAULT_DIMS.bridge}*`} mm
          </Html>
          <Html position={[outerX + 0.05, topY, -temple * S * 0.6]} center className="dim-label">
            temple {frame.temple_length_mm ?? `${DEFAULT_DIMS.temple}*`} mm
          </Html>
        </>
      )}
    </group>
  );
}

const VIEWS = { front: [0, 0.1, 3.4], side: [3.4, 0.2, -0.45], three: [2.6, 0.8, 2.6] };

// One-shot camera move to a preset; hands control back to OrbitControls when it arrives.
function CameraRig({ view, onDone }) {
  const target = useMemo(() => new THREE.Vector3(...VIEWS[view]), [view]);
  useFrame(({ camera }) => {
    camera.position.lerp(target, 0.1);
    camera.lookAt(0, 0, -0.45);
    if (camera.position.distanceTo(target) < 0.01) onDone();
  });
  return null;
}

export default function Glasses3D({ frame, colour, tint = "clear", fold = false, showDims = false, autoRotate = true,
  view = null, onViewDone = () => {} }) {
  return (
    <Canvas shadows camera={{ position: [2.6, 0.8, 2.6], fov: 35 }} dpr={[1, 2]}>
      <color attach="background" args={["#f3f3f0"]} />
      <hemisphereLight intensity={0.7} groundColor="#b9bcc4" />
      <directionalLight position={[3, 4, 3]} intensity={2.2} castShadow />
      <directionalLight position={[-3, 2, -2]} intensity={0.9} />
      <pointLight position={[0, 1, 2]} intensity={1.2} />
      <Glasses frame={frame} colour={colour} tint={tint} fold={fold} showDims={showDims} />
      <ContactShadows position={[0, -0.45, -0.3]} opacity={0.35} scale={5} blur={2.5} far={1.5} />
      {view && <CameraRig view={view} onDone={onViewDone} />}
      <OrbitControls enablePan={false} minDistance={1.4} maxDistance={5} autoRotate={autoRotate && !view}
        autoRotateSpeed={1.2} target={[0, 0, -0.45]} />
    </Canvas>
  );
}
