<script setup lang="ts">
import { computed, defineExpose, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { Line2 } from 'three/addons/lines/Line2.js'
import { LineGeometry } from 'three/addons/lines/LineGeometry.js'
import { LineMaterial } from 'three/addons/lines/LineMaterial.js'
import { bandColor, offColor, type BandColorMap } from '../bands'
import { MASK_BG_HEX, MASK_STROKE_COLOR, buildLayerMaskColorMap } from '../maskPalette'
import { strokeOrderVertexColors } from '../strokeOrder'
import {
  depthBounds,
  depthColorHex,
  depthColorNumber,
  formatMetricSize,
  metricSourceLabel,
} from '../graphUtils'
import type { GraphEdgeFilter, GraphNode, LayerModel, SceneGraph, Track, ViewMode } from '../types'
import { locale, t, themeName } from '../i18n'

export type ExportPngMode =
  | 'occlude'
  | 'ghost'
  | 'clean'
  | 'stroke'
  | 'mask-occlude'
  | 'mask-ghost'
  | 'mask-clean'
  | 'mask-stroke'
  | 'order'

const PLANE_WIDTH = 6
const SPACING = 0.42
const NIGHT_SCENE_BG = 0x141414
const DAY_SCENE_BG = 0xf4f0e8

function viewportBackground(useMask: boolean): number | string {
  if (useMask) return MASK_BG_HEX
  return themeName.value === 'day' ? DAY_SCENE_BG : NIGHT_SCENE_BG
}

type LineStyle = {
  depthTest: boolean
  dashed: boolean
  transparent: boolean
  renderOrder: number
  linewidth: number
  opacity?: number
}

const props = defineProps<{
  layers: LayerModel[]
  canvasWidth: number
  canvasHeight: number
  activeLayerId: string | null
  mode: ViewMode
  track: Track | null
  stroke: number[][]
  orderPreview: boolean
  inkGeneration: number
  bandColors: BandColorMap
  showLayerBorders: boolean
  showSolidMask: boolean
  graph: SceneGraph | null
  showGraph: boolean
  edgeFilter: GraphEdgeFilter
  activeNodeId: string | null
  hoverNodeId: string | null
  hoverEdgeId: string | null
}>()

const emit = defineEmits<{
  stroke: [points: number[][]]
  select: [id: string]
  transform: [payload: { id: string; x: number; y: number; scale: number }]
  'select-node': [id: string | null]
  'hover-node': [id: string | null]
}>()

const host = ref<HTMLDivElement | null>(null)
const hint = ref(t('drawHint'))
const graphBounds = computed(() => depthBounds(props.graph))
const labelRefs = new Map<string, HTMLElement>()

function setLabelRef(id: string, el: unknown) {
  if (el instanceof HTMLElement) labelRefs.set(id, el)
  else labelRefs.delete(id)
}

type PlaneRecord = {
  mesh: THREE.Mesh
  border: THREE.LineSegments
  url: string
  origMaterial: THREE.MeshBasicMaterial
  maskMaterial: THREE.Material | null
  maskKey: string
}

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.OrthographicCamera | null = null
let controls: OrbitControls | null = null
let hitPlane: THREE.Mesh | null = null
let frameId = 0
let observer: ResizeObserver | null = null
let drawing = false
let livePoints: { x: number; y: number }[] = []
let editing = false
let editOrigin: { x: number; y: number } | null = null
let editStart: { x: number; y: number } | null = null
let editLayer: LayerModel | null = null
let pointerDownClient: { x: number; y: number } | null = null
let lastHoveredNodeId: string | null = null

const planes = new THREE.Group()
const strokes = new THREE.Group()
const graphGroup = new THREE.Group()
const records = new Map<string, PlaneRecord>()
const textures = new Map<string, THREE.Texture>()
const lineMaterials: LineMaterial[] = []
const graphLineMaterials: LineMaterial[] = []
const graphNodeMeshes: THREE.Mesh[] = []
const graphNodeWorldPos = new Map<string, THREE.Vector3>()
const projVec = new THREE.Vector3()
const raycaster = new THREE.Raycaster()
const loader = new THREE.TextureLoader()

function worldSize() {
  const width = PLANE_WIDTH
  const height = props.canvasWidth > 0 ? (PLANE_WIDTH * props.canvasHeight) / props.canvasWidth : PLANE_WIDTH
  return { width, height }
}

function viewAspect() {
  const element = renderer?.domElement
  if (!element || element.clientHeight === 0) return 1
  return element.clientWidth / element.clientHeight
}

function updateFrustum() {
  if (!camera) return
  const { width, height } = worldSize()
  const aspect = viewAspect()
  const imageAspect = width / height
  const halfH = aspect > imageAspect ? height / 2 : width / 2 / aspect
  const halfW = aspect > imageAspect ? halfH * aspect : width / 2
  camera.left = -halfW
  camera.right = halfW
  camera.top = halfH
  camera.bottom = -halfH
  camera.near = 0.01
  camera.far = 200
  camera.updateProjectionMatrix()
}

function frameFront(message: string) {
  if (!camera || !controls) return
  controls.enabled = false
  camera.zoom = 1
  camera.position.set(0, 0, 8)
  camera.up.set(0, 1, 0)
  controls.target.set(0, 0, 0)
  camera.lookAt(0, 0, 0)
  updateFrustum()
  controls.update()
  hint.value = message
}

function frameDraw() {
  frameFront(t('drawHint'))
}

function frameEdit() {
  frameFront(t('editHint'))
}

watch(locale, () => {
  if (props.mode === 'edit') frameEdit()
  else if (props.mode === 'draw') frameDraw()
})

watch(themeName, () => {
  if (!scene) return
  scene.background = new THREE.Color(viewportBackground(props.showSolidMask))
})

function resetToDrawView() {
  if (!camera || !controls) return
  camera.zoom = 1
  camera.position.set(0, 0, 8)
  camera.up.set(0, 1, 0)
  controls.target.set(0, 0, 0)
  camera.lookAt(0, 0, 0)
  updateFrustum()
  controls.update()
  hint.value = props.mode === 'observe' ? '已回正到绘制视角，可继续拖动旋转' : hint.value
}

function frameObserve() {
  if (!camera || !controls) return
  controls.enabled = true
  const { width, height } = worldSize()
  const maxDepth = props.layers.reduce((max, layer) => Math.max(max, layer.depth), 1)
  const midZ = -((1 + maxDepth) / 2) * SPACING
  controls.target.set(0, 0, midZ)
  camera.position.set(-width * 0.72, height * 0.4, midZ + width * 0.72)
  camera.up.set(0, 1, 0)
  camera.lookAt(controls.target)
  updateFrustum()
  controls.update()
  hint.value = '拖动旋转查看遮挡，绘制已锁定'
}

function textureFor(url: string) {
  const cached = textures.get(url)
  if (cached) return cached
  const texture = loader.load(url)
  texture.colorSpace = THREE.SRGBColorSpace
  texture.anisotropy = renderer?.capabilities.getMaxAnisotropy() ?? 1
  textures.set(url, texture)
  return texture
}

function planePlacement(layer: LayerModel) {
  const full = worldSize()
  const displayWidth = layer.pixelWidth * layer.scale
  const displayHeight = layer.pixelHeight * layer.scale
  const width = full.width * (displayWidth / props.canvasWidth)
  const height = full.height * (displayHeight / props.canvasHeight)
  const cx = ((layer.x + displayWidth / 2) / props.canvasWidth - 0.5) * full.width
  const cy = (0.5 - (layer.y + displayHeight / 2) / props.canvasHeight) * full.height
  return { width, height, cx, cy }
}

function planeZ(layer: LayerModel) {
  const siblings = props.layers
    .filter((item) => item.depth === layer.depth)
    .map((item) => item.id)
    .sort()
  const index = Math.max(0, siblings.indexOf(layer.id))
  return -layer.depth * SPACING - index * 0.02
}

function disposePlaneRecord(record: PlaneRecord) {
  record.mesh.geometry.dispose()
  record.border.geometry.dispose()
  const borderMat = record.border.material
  if (Array.isArray(borderMat)) borderMat.forEach((item) => item.dispose())
  else borderMat.dispose()
  record.origMaterial.dispose()
  record.maskMaterial?.dispose()
}

function setBorder(record: PlaneRecord, active: boolean) {
  const material = record.border.material
  if (material instanceof THREE.LineBasicMaterial) material.color.set(active ? 0xffb703 : 0x6a6a6a)
  record.border.visible = props.showLayerBorders
}

function syncBorderVisibility() {
  for (const record of records.values()) {
    record.border.visible = props.showLayerBorders
  }
}

function createSolidMaskMaterial(map: THREE.Texture | null, hex: string): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    uniforms: {
      uMap: { value: map },
      uHasMap: { value: map ? 1 : 0 },
      uColor: { value: new THREE.Color(hex) },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: `
      uniform sampler2D uMap;
      uniform float uHasMap;
      uniform vec3 uColor;
      varying vec2 vUv;
      void main() {
        if (uHasMap > 0.5 && texture2D(uMap, vUv).a < 0.5) discard;
        gl_FragColor = vec4(uColor, 1.0);
        #include <colorspace_fragment>
      }
    `,
    side: THREE.DoubleSide,
    depthWrite: true,
  })
}

function applyPlaneMaterials(useMask: boolean) {
  if (!scene) return
  scene.background = new THREE.Color(viewportBackground(useMask))
  if (!useMask) {
    for (const record of records.values()) {
      record.mesh.material = record.origMaterial
    }
    return
  }
  const maskColors = buildLayerMaskColorMap(props.layers)
  for (const layer of props.layers) {
    const record = records.get(layer.id)
    if (!record) continue
    const desiredKey = layer.background ? 'bg' : (maskColors.get(layer.id)?.hex ?? '#38bdf8')
    if (!record.maskMaterial || record.maskKey !== desiredKey) {
      record.maskMaterial?.dispose()
      record.maskMaterial = layer.background
        ? new THREE.MeshBasicMaterial({
            color: MASK_BG_HEX,
            side: THREE.DoubleSide,
            depthWrite: true,
          })
        : createSolidMaskMaterial(record.origMaterial.map, desiredKey)
      record.maskKey = desiredKey
    }
    record.mesh.material = record.maskMaterial
  }
}

function createPlane(layer: LayerModel): PlaneRecord {
  const place = planePlacement(layer)
  const geometry = new THREE.PlaneGeometry(place.width, place.height)
  const origMaterial = new THREE.MeshBasicMaterial({
    map: textureFor(layer.imageUrl),
    alphaTest: 0.5,
    side: THREE.DoubleSide,
    depthWrite: true,
  })
  const mesh = new THREE.Mesh(geometry, origMaterial)
  mesh.name = layer.id
  const border = new THREE.LineSegments(
    new THREE.EdgesGeometry(geometry),
    new THREE.LineBasicMaterial({ color: 0x6a6a6a }),
  )
  border.position.z = 0.02
  mesh.add(border)
  return { mesh, border, url: layer.imageUrl, origMaterial, maskMaterial: null, maskKey: '' }
}

function syncPlanes() {
  if (!scene) return
  const alive = new Set(props.layers.map((layer) => layer.id))
  for (const [id, record] of records) {
    if (alive.has(id)) continue
    planes.remove(record.mesh)
    disposePlaneRecord(record)
    records.delete(id)
  }
  for (const layer of props.layers) {
    let record = records.get(layer.id)
    if (!record || record.url !== layer.imageUrl) {
      if (record) {
        planes.remove(record.mesh)
        disposePlaneRecord(record)
      }
      record = createPlane(layer)
      records.set(layer.id, record)
      planes.add(record.mesh)
    } else {
      const place = planePlacement(layer)
      record.mesh.scale.set(1, 1, 1)
      record.mesh.geometry.dispose()
      record.mesh.geometry = new THREE.PlaneGeometry(place.width, place.height)
      record.border.geometry.dispose()
      record.border.geometry = new THREE.EdgesGeometry(record.mesh.geometry)
    }
    const place = planePlacement(layer)
    record.mesh.position.set(place.cx, place.cy, planeZ(layer))
    record.mesh.visible = layer.visible
    setBorder(record, layer.id === props.activeLayerId)
  }
  applyPlaneMaterials(props.showSolidMask)
  if (hitPlane) {
    const { width, height } = worldSize()
    hitPlane.geometry.dispose()
    hitPlane.geometry = new THREE.PlaneGeometry(width, height)
  }
}

function pixelToWorld(x: number, y: number, slotDepth: number) {
  const { width, height } = worldSize()
  return new THREE.Vector3(
    (x / props.canvasWidth - 0.5) * width,
    (0.5 - y / props.canvasHeight) * height,
    -slotDepth * SPACING,
  )
}

function clearStrokes() {
  for (const child of [...strokes.children]) {
    strokes.remove(child)
    const geometry = (child as THREE.Object3D & { geometry?: THREE.BufferGeometry }).geometry
    geometry?.dispose()
    const material = (child as THREE.Object3D & { material?: THREE.Material | THREE.Material[] }).material
    if (Array.isArray(material)) material.forEach((item) => item.dispose())
    else material?.dispose()
  }
  lineMaterials.length = 0
}

function updateLineResolution() {
  if (!renderer) return
  const width = renderer.domElement.clientWidth
  const height = renderer.domElement.clientHeight
  for (const material of lineMaterials) material.resolution.set(width, height)
  for (const material of graphLineMaterials) material.resolution.set(width, height)
}

function clearGraph() {
  for (const child of [...graphGroup.children]) {
    graphGroup.remove(child)
    child.traverse((obj) => {
      const geometry = (obj as THREE.Object3D & { geometry?: THREE.BufferGeometry }).geometry
      geometry?.dispose()
      const material = (obj as THREE.Object3D & { material?: THREE.Material | THREE.Material[] }).material
      if (Array.isArray(material)) material.forEach((item) => item.dispose())
      else material?.dispose()
    })
  }
  graphLineMaterials.length = 0
  graphNodeMeshes.length = 0
  graphNodeWorldPos.clear()
}

function graphNodePosition(node: GraphNode, frame: SceneGraph['frame']): THREE.Vector3 {
  const canvasX = frame.x + node.center[0] * frame.width
  const canvasY = frame.y + node.center[1] * frame.height
  const { width, height } = worldSize()
  const cw = props.canvasWidth > 0 ? props.canvasWidth : 1
  const ch = props.canvasHeight > 0 ? props.canvasHeight : 1
  const wx = (canvasX / cw - 0.5) * width
  const wy = (0.5 - canvasY / ch) * height
  let wz = 0.06
  if (props.mode === 'observe') {
    const layer = props.layers.find((item) => item.id === node.layerId)
    wz = (layer ? planeZ(layer) : -node.depth * SPACING) + 0.04
  }
  return new THREE.Vector3(wx, wy, wz)
}

function addDashedRing(center: THREE.Vector3, radius: number, color: number, observe: boolean) {
  if (!renderer) return
  const segments = 32
  const positions: number[] = []
  for (let i = 0; i <= segments; i += 1) {
    const theta = (i / segments) * Math.PI * 2
    positions.push(center.x + Math.cos(theta) * radius, center.y + Math.sin(theta) * radius, center.z)
  }
  const geometry = new LineGeometry()
  geometry.setPositions(positions)
  const material = new LineMaterial({
    color,
    linewidth: 1.6,
    depthTest: observe,
    depthWrite: false,
    transparent: true,
    opacity: 0.85,
    dashed: true,
    dashSize: 0.045,
    gapSize: 0.03,
  })
  material.resolution.set(renderer.domElement.clientWidth, renderer.domElement.clientHeight)
  const line = new Line2(geometry, material)
  line.frustumCulled = false
  line.computeLineDistances()
  line.renderOrder = observe ? 5 : 9
  graphGroup.add(line)
  graphLineMaterials.push(material)
}

function updateProjectedLabels() {
  if (!renderer || !camera || !props.showGraph || !props.graph) return
  const width = renderer.domElement.clientWidth
  const height = renderer.domElement.clientHeight
  if (width === 0 || height === 0) return
  for (const [id, worldPos] of graphNodeWorldPos) {
    const el = labelRefs.get(id)
    if (!el) continue
    projVec.copy(worldPos).project(camera)
    if (projVec.z < -1 || projVec.z > 1) {
      el.style.display = 'none'
      continue
    }
    const sx = (projVec.x * 0.5 + 0.5) * width
    const sy = (-projVec.y * 0.5 + 0.5) * height
    el.style.display = ''
    el.style.transform = `translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px)`
  }
}

function syncGraph() {
  clearGraph()
  const graph = props.graph
  if (!scene || !renderer || !props.showGraph || !graph || graph.nodes.length === 0) {
    graphGroup.visible = false
    if (lastHoveredNodeId !== null) {
      lastHoveredNodeId = null
      emit('hover-node', null)
    }
    return
  }
  graphGroup.visible = true
  const observe = props.mode === 'observe'
  const bounds = depthBounds(graph)
  const activeNode = props.activeNodeId ? graph.nodes.find((n) => n.id === props.activeNodeId) ?? null : null
  const activeLayer = activeNode?.layerId ?? null

  for (const node of graph.nodes) {
    const pos = graphNodePosition(node, graph.frame)
    graphNodeWorldPos.set(node.id, pos)

    const isActive = node.id === props.activeNodeId
    const isHovered = node.id === props.hoverNodeId
    const sameLayerSibling = Boolean(activeLayer && node.layerId === activeLayer && !isActive)
    const color = depthColorNumber(node.depth, bounds.min, bounds.max)
    const radius = isActive ? 0.115 : isHovered ? 0.098 : 0.08

    const sphere = new THREE.Mesh(
      new THREE.SphereGeometry(radius, 18, 14),
      new THREE.MeshBasicMaterial({
        color,
        depthTest: observe,
        depthWrite: false,
        transparent: !observe,
      }),
    )
    sphere.position.copy(pos)
    sphere.userData.nodeId = node.id
    sphere.renderOrder = observe ? 4 : 8
    graphGroup.add(sphere)
    graphNodeMeshes.push(sphere)

    if (isActive || isHovered) {
      const ring = new THREE.Mesh(
        new THREE.RingGeometry(radius + 0.024, radius + 0.052, 28),
        new THREE.MeshBasicMaterial({
          color: isActive ? 0xffd166 : 0xffffff,
          side: THREE.DoubleSide,
          depthTest: observe,
          depthWrite: false,
          transparent: true,
          opacity: isActive ? 0.96 : 0.85,
        }),
      )
      ring.position.copy(pos)
      ring.renderOrder = observe ? 5 : 9
      graphGroup.add(ring)
    } else if (sameLayerSibling) {
      addDashedRing(pos, radius + 0.045, 0xffd166, observe)
    }
  }

  for (const edge of graph.edges) {
    if (props.edgeFilter === 'occluded') {
      if (!edge.occlusion.occluded && !edge.occlusion.coplanarOverlap) continue
    } else if (props.edgeFilter === 'selected') {
      if (props.activeNodeId) {
        if (edge.u !== props.activeNodeId && edge.v !== props.activeNodeId) continue
      } else if (!edge.occlusion.occluded && !edge.occlusion.coplanarOverlap) {
        continue
      }
    }

    const pU = graphNodeWorldPos.get(edge.u)
    const pV = graphNodeWorldPos.get(edge.v)
    if (!pU || !pV) continue

    const isHoveredEdge = props.hoverEdgeId === edge.id
    const touchesActive = Boolean(props.activeNodeId && (edge.u === props.activeNodeId || edge.v === props.activeNodeId))
    const touchesHover = Boolean(props.hoverNodeId && (edge.u === props.hoverNodeId || edge.v === props.hoverNodeId))
    const highlighted = isHoveredEdge || touchesActive || touchesHover

    let color = 0x94a3b8
    let linewidth = 1.2
    let opacity = 0.18
    let dashed = true

    if (edge.occlusion.occluded) {
      color = highlighted ? 0xff8585 : 0xff6b6b
      linewidth = highlighted ? 3.2 : 2.2
      opacity = highlighted ? 0.96 : 0.82
      dashed = false
    } else if (edge.occlusion.coplanarOverlap) {
      color = highlighted ? 0xffb876 : 0xf4a261
      linewidth = highlighted ? 3.0 : 2.0
      opacity = highlighted ? 0.95 : 0.78
      dashed = false
    } else if (highlighted) {
      color = 0xcbd5e1
      linewidth = isHoveredEdge ? 2.4 : 1.8
      opacity = isHoveredEdge ? 0.95 : 0.78
      dashed = true
    }

    const geometry = new LineGeometry()
    geometry.setPositions([pU.x, pU.y, pU.z, pV.x, pV.y, pV.z])
    const material = new LineMaterial({
      color,
      linewidth,
      depthTest: observe,
      depthWrite: false,
      transparent: true,
      opacity,
      dashed,
      dashSize: 0.12,
      gapSize: 0.08,
    })
    material.resolution.set(renderer.domElement.clientWidth, renderer.domElement.clientHeight)
    const line = new Line2(geometry, material)
    line.frustumCulled = false
    if (dashed) line.computeLineDistances()
    line.renderOrder = observe ? (highlighted ? 3 : 2) : highlighted ? 6 : 5
    graphGroup.add(line)
    graphLineMaterials.push(material)
  }

  void nextTick(updateProjectedLabels)
}

function defaultLineStyle(dashed: boolean): LineStyle {
  const observe = props.mode === 'observe'
  return {
    depthTest: observe,
    dashed,
    transparent: dashed || !observe,
    renderOrder: observe ? 0 : 2,
    linewidth: observe ? 3 : 4,
  }
}

function addLine(positions: number[], color: number, style: LineStyle, vertexColors?: number[]) {
  if (!renderer || positions.length < 6) return
  const geometry = new LineGeometry()
  geometry.setPositions(positions)
  const colored = Boolean(vertexColors && vertexColors.length === positions.length)
  if (colored && vertexColors) geometry.setColors(vertexColors)
  const material = new LineMaterial({
    color: colored ? 0xffffff : color,
    vertexColors: colored,
    linewidth: style.linewidth,
    depthTest: style.depthTest,
    depthWrite: false,
    transparent: style.transparent,
    opacity: style.opacity ?? 1,
    dashed: style.dashed,
    dashSize: 6,
    gapSize: 4,
  })
  material.resolution.set(renderer.domElement.clientWidth, renderer.domElement.clientHeight)
  const line = new Line2(geometry, material)
  line.frustumCulled = false
  if (style.dashed) line.computeLineDistances()
  line.renderOrder = style.renderOrder
  strokes.add(line)
  lineMaterials.push(material)
}

function addDot(
  x: number,
  y: number,
  slotDepth: number,
  color: number,
  style?: { depthTest: boolean; transparent: boolean; renderOrder: number; opacity?: number },
) {
  const observe = props.mode === 'observe'
  const depthTest = style?.depthTest ?? observe
  const transparent = style?.transparent ?? !observe
  const mesh = new THREE.Mesh(
    new THREE.SphereGeometry(0.035, 14, 10),
    new THREE.MeshBasicMaterial({
      color,
      depthTest,
      depthWrite: false,
      transparent,
      opacity: style?.opacity ?? 1,
    }),
  )
  mesh.position.copy(pixelToWorld(x, y, slotDepth))
  mesh.renderOrder = style?.renderOrder ?? (observe ? 0 : 3)
  strokes.add(mesh)
}

function strokeDepth(slotDepth: number) {
  return props.mode === 'draw' ? 0 : slotDepth
}

function orderColorBySample(track: Track): Map<number, [number, number, number]> {
  const bySample = new Map<number, { x: number; y: number }>()
  for (const segment of track.segments) {
    for (const point of segment.points) bySample.set(point.sample, { x: point.x, y: point.y })
  }
  const ordered = [...bySample.entries()].sort((left, right) => left[0] - right[0])
  const colors = strokeOrderVertexColors(ordered.map((entry) => [entry[1].x, entry[1].y]))
  const byColor = new Map<number, [number, number, number]>()
  ordered.forEach((entry, index) => {
    byColor.set(entry[0], [
      colors[index * 3] ?? 1,
      colors[index * 3 + 1] ?? 1,
      colors[index * 3 + 2] ?? 1,
    ])
  })
  return byColor
}

function orderPointColor(rgb: [number, number, number]): number {
  return new THREE.Color().setRGB(rgb[0], rgb[1], rgb[2], THREE.LinearSRGBColorSpace).getHex()
}

function drawOrderTrack(track: Track) {
  /** Current candidate depths stay; only the band color is replaced by draw order. */
  const colors = orderColorBySample(track)
  for (const segment of track.segments) {
    const positions: number[] = []
    const vertexColors: number[] = []
    for (const point of segment.points) {
      const world = pixelToWorld(point.x, point.y, point.slotDepth)
      positions.push(world.x, world.y, world.z)
      const rgb = colors.get(point.sample) ?? [1, 1, 1]
      vertexColors.push(rgb[0], rgb[1], rgb[2])
    }
    const dashed = segment.relation === 'off'
    if (segment.points.length === 1) {
      const only = segment.points[0]
      if (only) {
        addDot(only.x, only.y, only.slotDepth, orderPointColor(colors.get(only.sample) ?? [1, 1, 1]), {
          depthTest: true,
          transparent: false,
          renderOrder: 0,
        })
      }
    } else {
      addLine(
        positions,
        0xffffff,
        {
          depthTest: true,
          dashed,
          transparent: dashed,
          renderOrder: 0,
          linewidth: 4,
        },
        vertexColors,
      )
    }
  }
  for (const point of track.breaks) {
    addDot(point.x, point.y, 0.15, 0xff5a5a, {
      depthTest: true,
      transparent: false,
      renderOrder: 0,
    })
  }
}

function drawLive() {
  if (livePoints.length === 1) {
    const only = livePoints[0]
    if (only) addDot(only.x, only.y, 0, 0xffffff)
    return
  }
  const positions: number[] = []
  for (const point of livePoints) {
    const world = pixelToWorld(point.x, point.y, 0)
    positions.push(world.x, world.y, world.z)
  }
  addLine(positions, 0xffffff, defaultLineStyle(false))
}

function segmentPositions(segment: Track['segments'][number], useRealDepth: boolean): number[] {
  const positions: number[] = []
  for (const point of segment.points) {
    const depth = useRealDepth ? point.slotDepth : strokeDepth(point.slotDepth)
    const world = pixelToWorld(point.x, point.y, depth)
    positions.push(world.x, world.y, world.z)
  }
  return positions
}

function drawTrack(track: Track) {
  for (const segment of track.segments) {
    const positions = segmentPositions(segment, false)
    const color =
      segment.relation === 'off' ? offColor(props.bandColors) : bandColor(segment.label, props.bandColors)
    if (segment.points.length === 1) {
      const only = segment.points[0]
      if (only) addDot(only.x, only.y, strokeDepth(only.slotDepth), color)
    } else {
      addLine(positions, color, defaultLineStyle(segment.relation === 'off'))
    }
  }
  for (const point of track.breaks) addDot(point.x, point.y, props.mode === 'draw' ? 0 : 0.15, 0xff5a5a)
}

function drawTrackGeometryOnly(track: Track, color = 0xffffff) {
  /** Scene layers stay; stroke is one flat path — no on/off, no occlusion. */
  const bySample = new Map<number, { x: number; y: number }>()
  for (const segment of track.segments) {
    for (const point of segment.points) {
      bySample.set(point.sample, { x: point.x, y: point.y })
    }
  }
  const ordered = [...bySample.entries()].sort((left, right) => left[0] - right[0]).map((entry) => entry[1])
  if (ordered.length === 0) return
  if (ordered.length === 1) {
    const only = ordered[0]
    if (only) {
      addDot(only.x, only.y, 0, color, {
        depthTest: false,
        transparent: false,
        renderOrder: 10,
      })
    }
    return
  }
  const positions: number[] = []
  for (const point of ordered) {
    const world = pixelToWorld(point.x, point.y, 0)
    positions.push(world.x, world.y, world.z)
  }
  addLine(positions, color, {
    depthTest: false,
    dashed: false,
    transparent: false,
    renderOrder: 10,
    linewidth: 4,
  })
}

function drawTrackForExport(track: Track, mode: 'occlude' | 'ghost') {
  const ghost = mode === 'ghost'
  if (ghost) {
    for (const segment of track.segments) {
      const positions = segmentPositions(segment, true)
      const color =
        segment.relation === 'off' ? offColor(props.bandColors) : bandColor(segment.label, props.bandColors)
      if (segment.points.length === 1) {
        const only = segment.points[0]
        if (only) {
          addDot(only.x, only.y, only.slotDepth, color, {
            depthTest: false,
            transparent: true,
            renderOrder: -1,
            opacity: 0.45,
          })
        }
      } else {
        addLine(positions, color, {
          depthTest: false,
          dashed: true,
          transparent: true,
          renderOrder: -1,
          linewidth: 3,
          opacity: 0.55,
        })
      }
    }
  }
  for (const segment of track.segments) {
    const positions = segmentPositions(segment, true)
    const color =
      segment.relation === 'off' ? offColor(props.bandColors) : bandColor(segment.label, props.bandColors)
    const dashed = segment.relation === 'off'
    if (segment.points.length === 1) {
      const only = segment.points[0]
      if (only) {
        addDot(only.x, only.y, only.slotDepth, color, {
          depthTest: true,
          transparent: false,
          renderOrder: 0,
        })
      }
    } else {
      addLine(positions, color, {
        depthTest: true,
        dashed,
        transparent: dashed,
        renderOrder: 0,
        linewidth: 3,
      })
    }
  }
  for (const point of track.breaks) {
    addDot(point.x, point.y, 0.15, 0xff5a5a, {
      depthTest: true,
      transparent: false,
      renderOrder: 0,
    })
  }
}

function applyFrontCamera() {
  if (!camera || !controls) return
  camera.zoom = 1
  camera.position.set(0, 0, 8)
  camera.up.set(0, 1, 0)
  controls.target.set(0, 0, 0)
  camera.lookAt(0, 0, 0)
  updateFrustum()
  controls.update()
}

function exportContentFrame() {
  // Prefer the marked background layer. Scene canvas is often larger and leaves
  // dark empty margins around that inset background.
  const background = props.layers.find((layer) => layer.background && layer.visible)
  if (background) {
    const width = background.pixelWidth * background.scale
    const height = background.pixelHeight * background.scale
    return { x: background.x, y: background.y, width, height }
  }
  return { x: 0, y: 0, width: props.canvasWidth, height: props.canvasHeight }
}

function applyContentFrustum(frame: { x: number; y: number; width: number; height: number }) {
  if (!camera) return
  const full = worldSize()
  const left = (frame.x / props.canvasWidth - 0.5) * full.width
  const right = ((frame.x + frame.width) / props.canvasWidth - 0.5) * full.width
  const top = (0.5 - frame.y / props.canvasHeight) * full.height
  const bottom = (0.5 - (frame.y + frame.height) / props.canvasHeight) * full.height
  camera.left = Math.min(left, right)
  camera.right = Math.max(left, right)
  camera.top = Math.max(top, bottom)
  camera.bottom = Math.min(top, bottom)
  camera.near = 0.01
  camera.far = 200
  camera.updateProjectionMatrix()
}

function exportPixelSize(frame: { width: number; height: number }) {
  const maxEdge = 4096
  let width = Math.max(1, Math.round(frame.width))
  let height = Math.max(1, Math.round(frame.height))
  const long = Math.max(width, height)
  if (long > maxEdge) {
    const scale = maxEdge / long
    width = Math.max(1, Math.round(width * scale))
    height = Math.max(1, Math.round(height * scale))
  }
  return { width, height }
}

function exportPng(mode: ExportPngMode): string {
  if (!renderer || !scene || !camera || !controls) {
    throw new Error('视口尚未就绪')
  }
  const isOrder = mode === 'order'
  const isMask = mode.startsWith('mask-')
  const baseMode = (isOrder ? 'order' : isMask ? mode.slice(5) : mode) as
    | 'occlude'
    | 'ghost'
    | 'clean'
    | 'stroke'
    | 'order'
  if (isOrder) {
    if (!props.track) throw new Error('请先选择一条深度候选')
  } else if (baseMode !== 'clean' && !props.track) {
    throw new Error('请先选择一条深度候选')
  }

  const snapshot = {
    position: camera.position.clone(),
    up: camera.up.clone(),
    target: controls.target.clone(),
    zoom: camera.zoom,
    controlsEnabled: controls.enabled,
    pixelRatio: renderer.getPixelRatio(),
  }
  const borderWas = new Map<string, boolean>()
  for (const [id, record] of records) {
    borderWas.set(id, record.border.visible)
    record.border.visible = false
  }
  const graphWasVisible = graphGroup.visible
  graphGroup.visible = false

  try {
    applyPlaneMaterials(isMask)

    const frame = exportContentFrame()
    const { width, height } = exportPixelSize(frame)
    renderer.setPixelRatio(1)
    renderer.setSize(width, height, false)
    camera.zoom = 1
    camera.position.set(0, 0, 8)
    camera.up.set(0, 1, 0)
    controls.target.set(0, 0, 0)
    camera.lookAt(0, 0, 0)
    applyContentFrustum(frame)
    controls.update()
    clearStrokes()
    if (isOrder && props.track) {
      drawOrderTrack(props.track)
      updateLineResolution()
    } else if (baseMode === 'stroke' && props.track) {
      drawTrackGeometryOnly(props.track, isMask ? MASK_STROKE_COLOR : 0xffffff)
      updateLineResolution()
    } else if ((baseMode === 'occlude' || baseMode === 'ghost') && props.track) {
      drawTrackForExport(props.track, baseMode)
      updateLineResolution()
    }
    renderer.render(scene, camera)
    return renderer.domElement.toDataURL('image/png')
  } finally {
    applyPlaneMaterials(props.showSolidMask)
    for (const [id, record] of records) {
      record.border.visible = borderWas.get(id) ?? props.showLayerBorders
    }
    graphGroup.visible = graphWasVisible
    camera.position.copy(snapshot.position)
    camera.up.copy(snapshot.up)
    camera.zoom = snapshot.zoom
    controls.target.copy(snapshot.target)
    controls.enabled = snapshot.controlsEnabled
    camera.lookAt(controls.target)
    renderer.setPixelRatio(snapshot.pixelRatio)
    resize()
    controls.update()
    syncStroke()
  }
}

defineExpose({ exportPng })

function syncStroke() {
  clearStrokes()
  if (drawing) {
    drawLive()
    return
  }
  if (props.orderPreview && props.track) {
    drawOrderTrack(props.track)
    return
  }
  if (props.track) {
    drawTrack(props.track)
    return
  }
  if (livePoints.length >= 2) drawLive()
}

function pointerPixel(event: PointerEvent) {
  if (!renderer || !camera || !hitPlane) return null
  const rect = renderer.domElement.getBoundingClientRect()
  if (rect.width === 0 || rect.height === 0) return null
  const ndc = new THREE.Vector2(
    ((event.clientX - rect.left) / rect.width) * 2 - 1,
    -((event.clientY - rect.top) / rect.height) * 2 + 1,
  )
  raycaster.setFromCamera(ndc, camera)
  const hit = raycaster.intersectObject(hitPlane)[0]
  if (!hit) return null
  const { width, height } = worldSize()
  return {
    x: (hit.point.x / width + 0.5) * props.canvasWidth,
    y: (0.5 - hit.point.y / height) * props.canvasHeight,
  }
}

function layerAt(pixel: { x: number; y: number }) {
  const ordered = [...props.layers].sort((left, right) => left.depth - right.depth)
  for (const layer of ordered) {
    if (!layer.visible) continue
    const width = layer.pixelWidth * layer.scale
    const height = layer.pixelHeight * layer.scale
    if (pixel.x >= layer.x && pixel.x <= layer.x + width && pixel.y >= layer.y && pixel.y <= layer.y + height) {
      return layer
    }
  }
  return null
}

function hitGraphNode(event: PointerEvent): string | null {
  if (!renderer || !camera || !props.showGraph || graphNodeMeshes.length === 0) return null
  const rect = renderer.domElement.getBoundingClientRect()
  if (rect.width === 0 || rect.height === 0) return null
  const ndc = new THREE.Vector2(
    ((event.clientX - rect.left) / rect.width) * 2 - 1,
    -((event.clientY - rect.top) / rect.height) * 2 + 1,
  )
  raycaster.setFromCamera(ndc, camera)
  const hit = raycaster.intersectObjects(graphNodeMeshes, false)[0]
  return (hit?.object.userData.nodeId as string | undefined) ?? null
}

function onPointerDown(event: PointerEvent) {
  pointerDownClient = { x: event.clientX, y: event.clientY }
  if (props.mode === 'observe') return
  const pixel = pointerPixel(event)
  if (!pixel) return
  if (props.mode === 'edit') {
    const hit = layerAt(pixel)
    if (hit) emit('select', hit.id)
    const layer = hit ?? props.layers.find((item) => item.id === props.activeLayerId) ?? null
    if (!layer) return
    editing = true
    editLayer = { ...layer }
    editOrigin = { x: layer.x, y: layer.y }
    editStart = pixel
    try {
      renderer?.domElement.setPointerCapture(event.pointerId)
    } catch {
      // A programmatic pointer has no active id to capture.
    }
    return
  }
  drawing = true
  livePoints = [pixel]
  try {
    renderer?.domElement.setPointerCapture(event.pointerId)
  } catch {
    // A programmatic pointer has no active id to capture.
  }
  syncStroke()
}

function onPointerMove(event: PointerEvent) {
  if (props.mode === 'observe' || (props.mode === 'edit' && !editing)) {
    const hitId = hitGraphNode(event)
    if (hitId !== lastHoveredNodeId) {
      lastHoveredNodeId = hitId
      emit('hover-node', hitId)
    }
    if (renderer) renderer.domElement.style.cursor = hitId ? 'pointer' : ''
  }
  if (props.mode === 'edit') {
    if (!editing || !editLayer || !editOrigin || !editStart) return
    const pixel = pointerPixel(event)
    if (!pixel) return
    const next = {
      id: editLayer.id,
      x: Math.round(editOrigin.x + (pixel.x - editStart.x)),
      y: Math.round(editOrigin.y + (pixel.y - editStart.y)),
      scale: editLayer.scale,
    }
    emit('transform', next)
    return
  }
  if (!drawing) return
  const pixel = pointerPixel(event)
  if (!pixel) return
  const last = livePoints[livePoints.length - 1]
  if (last && Math.hypot(pixel.x - last.x, pixel.y - last.y) < 1.5) return
  livePoints.push(pixel)
  syncStroke()
}

function onPointerUp(event: PointerEvent) {
  try {
    if (renderer?.domElement.hasPointerCapture(event.pointerId)) {
      renderer.domElement.releasePointerCapture(event.pointerId)
    }
  } catch {
    // The pointer was not captured.
  }
  const isClick =
    pointerDownClient !== null &&
    Math.hypot(event.clientX - pointerDownClient.x, event.clientY - pointerDownClient.y) < 5
  pointerDownClient = null

  if (props.mode === 'observe') {
    if (isClick && props.showGraph) {
      const hitId = hitGraphNode(event)
      if (hitId) emit('select-node', hitId)
      else if (props.activeNodeId) emit('select-node', null)
    }
    return
  }
  if (props.mode === 'edit') {
    editing = false
    editLayer = null
    editOrigin = null
    editStart = null
    if (isClick && props.showGraph) {
      const hitId = hitGraphNode(event)
      if (hitId) emit('select-node', hitId)
    }
    return
  }
  if (!drawing) return
  drawing = false
  if (livePoints.length >= 2) emit('stroke', livePoints.map((point) => [point.x, point.y]))
  else {
    livePoints = []
    syncStroke()
  }
}

function onPointerLeave() {
  if (lastHoveredNodeId !== null) {
    lastHoveredNodeId = null
    emit('hover-node', null)
  }
  if (renderer) renderer.domElement.style.cursor = ''
}

function onWheel(event: WheelEvent) {
  if (props.mode !== 'edit') return
  const layer = props.layers.find((item) => item.id === props.activeLayerId)
  if (!layer) return
  event.preventDefault()
  const factor = event.deltaY < 0 ? 1.06 : 1 / 1.06
  const scale = Math.min(20, Math.max(0.05, Number((layer.scale * factor).toFixed(4))))
  emit('transform', { id: layer.id, x: layer.x, y: layer.y, scale })
}

function resize() {
  if (!renderer || !host.value) return
  const width = host.value.clientWidth
  const height = host.value.clientHeight
  if (width === 0 || height === 0) return
  renderer.setSize(width, height, false)
  updateFrustum()
  updateLineResolution()
  updateProjectedLabels()
}

function animate() {
  frameId = requestAnimationFrame(animate)
  if (props.mode === 'observe') controls?.update()
  if (renderer && scene && camera) {
    renderer.render(scene, camera)
    updateProjectedLabels()
  }
}

function init() {
  const element = host.value
  if (!element) return
  scene = new THREE.Scene()
  scene.background = new THREE.Color(viewportBackground(false))
  camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 200)
  renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  element.appendChild(renderer.domElement)
  controls = new OrbitControls(camera, renderer.domElement)
  controls.enableDamping = false
  controls.enabled = false
  const { width, height } = worldSize()
  hitPlane = new THREE.Mesh(
    new THREE.PlaneGeometry(width, height),
    new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, colorWrite: false }),
  )
  scene.add(hitPlane)
  scene.add(planes)
  scene.add(strokes)
  scene.add(graphGroup)
  renderer.domElement.addEventListener('pointerdown', onPointerDown)
  renderer.domElement.addEventListener('pointermove', onPointerMove)
  renderer.domElement.addEventListener('pointerup', onPointerUp)
  renderer.domElement.addEventListener('pointercancel', onPointerUp)
  renderer.domElement.addEventListener('pointerleave', onPointerLeave)
  renderer.domElement.addEventListener('wheel', onWheel, { passive: false })
  renderer.domElement.style.touchAction = 'none'
  if (props.mode === 'observe') frameObserve()
  else if (props.mode === 'edit') frameEdit()
  else frameDraw()
  syncPlanes()
  syncStroke()
  syncGraph()
  resize()
  animate()
}

onMounted(() => {
  init()
  if (host.value) {
    observer = new ResizeObserver(resize)
    observer.observe(host.value)
  }
})

onBeforeUnmount(() => {
  cancelAnimationFrame(frameId)
  observer?.disconnect()
  renderer?.domElement.removeEventListener('pointerdown', onPointerDown)
  renderer?.domElement.removeEventListener('pointermove', onPointerMove)
  renderer?.domElement.removeEventListener('pointerup', onPointerUp)
  renderer?.domElement.removeEventListener('pointercancel', onPointerUp)
  renderer?.domElement.removeEventListener('pointerleave', onPointerLeave)
  renderer?.domElement.removeEventListener('wheel', onWheel)
  controls?.dispose()
  clearStrokes()
  clearGraph()
  for (const record of records.values()) disposePlaneRecord(record)
  records.clear()
  for (const texture of textures.values()) texture.dispose()
  textures.clear()
  hitPlane?.geometry.dispose()
  renderer?.dispose()
})

watch(
  () =>
    props.layers
      .map(
        (layer) =>
          `${layer.id}:${layer.depth}:${layer.imageUrl}:${layer.x}:${layer.y}:${layer.scale}:${layer.visible ? 1 : 0}:${layer.background ? 1 : 0}`,
      )
      .join('|'),
  () => {
    syncPlanes()
    syncGraph()
  },
)
watch(
  () => props.showSolidMask,
  () => applyPlaneMaterials(props.showSolidMask),
)
watch(
  () => props.activeLayerId,
  () => {
    for (const layer of props.layers) {
      const record = records.get(layer.id)
      if (record) setBorder(record, layer.id === props.activeLayerId)
    }
  },
)
watch(
  () => props.showLayerBorders,
  () => syncBorderVisibility(),
)
watch(
  () => props.track,
  () => syncStroke(),
  { deep: true },
)
watch(
  () => [props.orderPreview, props.stroke] as const,
  () => syncStroke(),
)
watch(
  () => props.bandColors,
  () => syncStroke(),
  { deep: true },
)
watch(
  () => props.inkGeneration,
  () => {
    drawing = false
    livePoints = []
    syncStroke()
  },
)
watch(
  () => props.mode,
  (mode) => {
    drawing = false
    editing = false
    editLayer = null
    editOrigin = null
    editStart = null
    if (renderer) renderer.domElement.style.cursor = ''
    if (mode === 'observe') frameObserve()
    else if (mode === 'edit') frameEdit()
    else frameDraw()
    syncStroke()
    syncGraph()
  },
)
watch(
  () => [props.canvasWidth, props.canvasHeight],
  () => {
    syncPlanes()
    if (props.mode === 'observe') frameObserve()
    else if (props.mode === 'edit') frameEdit()
    else frameDraw()
    syncStroke()
    syncGraph()
  },
)
watch(
  () => [
    props.graph,
    props.showGraph,
    props.edgeFilter,
    props.activeNodeId,
    props.hoverNodeId,
    props.hoverEdgeId,
  ],
  () => syncGraph(),
)
</script>

<template>
  <div class="viewport">
    <div ref="host" class="host" />
    <div v-if="showGraph && graph && graph.nodes.length > 0" class="graph-labels" aria-hidden="true">
      <div
        v-for="node in graph.nodes"
        :key="node.id"
        :ref="(el) => setLabelRef(node.id, el)"
        class="graph-label"
        :class="{ active: node.id === activeNodeId, hovered: node.id === hoverNodeId }"
      >
        <span class="label-pill">
          <i
            class="label-dot"
            :style="{ background: depthColorHex(node.depth, graphBounds.min, graphBounds.max) }"
          />
          <span>{{ node.category }}</span>
        </span>
        <div v-if="node.id === activeNodeId || node.id === hoverNodeId" class="label-detail">
          <div>D{{ node.depth }} · ({{ node.center[0].toFixed(2) }}, {{ node.center[1].toFixed(2) }})</div>
          <div v-if="node.metric.width !== null || node.metric.height !== null">
            {{ formatMetricSize(node.metric.width, node.metric.height) }}
            ({{ metricSourceLabel(node.metric.source) }})
          </div>
          <div v-else>{{ Math.round(node.pixelSize[0]) }}×{{ Math.round(node.pixelSize[1]) }} px</div>
        </div>
      </div>
    </div>
    <button v-if="mode === 'observe'" type="button" class="reset-view" @click="resetToDrawView">回正视角</button>
    <p class="hint">{{ hint }}</p>
  </div>
</template>

<style scoped>
.viewport {
  position: relative;
  height: 100%;
  min-width: 0;
  background: #141414;
  overflow: hidden;
}
.host {
  position: absolute;
  inset: 0;
}
.host :deep(canvas) {
  display: block;
  width: 100%;
  height: 100%;
}
.graph-labels {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
  z-index: 1;
}
.graph-label {
  position: absolute;
  left: 0;
  top: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  will-change: transform;
  margin-left: 0;
  margin-top: 12px;
}
.label-pill {
  transform: translateX(-50%);
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 10px;
  border: 1px solid #3a3a3a;
  background: rgb(18 18 18 / 82%);
  color: #ececec;
  font-size: 11px;
  line-height: 1.25;
  white-space: nowrap;
}
.graph-label.hovered .label-pill {
  border-color: #ffffff;
}
.graph-label.active .label-pill {
  border-color: #ffd166;
  color: #ffd166;
  background: rgb(28 24 14 / 90%);
}
.label-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}
.label-detail {
  transform: translateX(-50%);
  padding: 3px 7px;
  border-radius: 5px;
  border: 1px solid #444;
  background: rgb(16 16 16 / 90%);
  color: #d4d4d4;
  font-size: 10.5px;
  line-height: 1.35;
  white-space: nowrap;
  text-align: center;
}
.graph-label.active .label-detail {
  border-color: #ffd166;
}
.reset-view {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 2;
  border: 1px solid #3d3d3d;
  border-radius: 6px;
  background: rgb(26 26 26 / 88%);
  color: #ececec;
  font: inherit;
  font-size: 12px;
  padding: 6px 10px;
  cursor: pointer;
}
.reset-view:hover {
  border-color: #f0a202;
}
.hint {
  position: absolute;
  left: 12px;
  bottom: 12px;
  margin: 0;
  padding: 4px 8px;
  border-radius: 4px;
  background: rgb(0 0 0 / 45%);
  color: #d7d7d7;
  font-size: 12px;
  pointer-events: none;
}
</style>
