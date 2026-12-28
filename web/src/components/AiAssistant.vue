<script setup>
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import {useAssistantPanel} from '../composables/useAssistantPanel.js';
import orbTexture from '../assets/assistant-crystal-orb.png';

const props = defineProps({record:Object, suspended:Boolean, docked:Boolean});
const open = ref(false), launcher = ref(null), loadCloseButton = ref(null);
const {component:panelComponent, loading:panelLoading, error:panelLoadError, load:loadPanel} = useAssistantPanel();
const position = ref(null), viewport = ref({left:0,top:0,width:0,height:0});
const dragging = ref(false), pressing = ref(false), launching = ref(false), landing = ref(false);
const hovering=ref(false);
const orbActive=computed(()=>open.value || hovering.value || dragging.value);
const motion = ref({x:0,y:0,angle:0,speed:0});
const launcherSize = 60, edge = 12;
const tesseractFaces = [
  {name:'front',style:{'--face-axis':'rotateY(0deg)','--frx':'18deg','--fry':'-22deg','--frz':'14deg'}},
  {name:'back',style:{'--face-axis':'rotateY(180deg)','--frx':'-20deg','--fry':'24deg','--frz':'-16deg'}},
  {name:'right',style:{'--face-axis':'rotateY(90deg)','--frx':'15deg','--fry':'18deg','--frz':'22deg'}},
  {name:'left',style:{'--face-axis':'rotateY(-90deg)','--frx':'-16deg','--fry':'-20deg','--frz':'-18deg'}},
  {name:'top',style:{'--face-axis':'rotateX(90deg)','--frx':'22deg','--fry':'14deg','--frz':'-20deg'}},
  {name:'bottom',style:{'--face-axis':'rotateX(-90deg)','--frx':'-24deg','--fry':'-15deg','--frz':'19deg'}},
];
const shardShapes = [
  'polygon(14% 0%,100% 22%,76% 100%,0% 68%)',
  'polygon(50% 0%,100% 62%,24% 100%,0% 34%)',
  'polygon(0% 18%,88% 0%,100% 84%,22% 100%)',
  'polygon(28% 0%,100% 38%,64% 100%,0% 76%)',
];
const shards = [
  {x:-26,y:-22,z:24,rx:165,ry:-110,rz:75,w:9,h:7,s:1.05,d:0},
  {x:27,y:-20,z:20,rx:-140,ry:135,rz:-80,w:8,h:9,s:.95,d:18},
  {x:30,y:18,z:26,rx:120,ry:160,rz:95,w:10,h:7,s:1.1,d:36},
  {x:-27,y:22,z:22,rx:-165,ry:-120,rz:-65,w:9,h:8,s:1,d:10},
  {x:2,y:-31,z:28,rx:190,ry:65,rz:110,w:7,h:10,s:.9,d:28},
  {x:-2,y:30,z:24,rx:-180,ry:-75,rz:-95,w:8,h:9,s:.95,d:46},
  {x:-31,y:2,z:18,rx:95,ry:-185,rz:60,w:10,h:6,s:.88,d:22},
  {x:31,y:-3,z:20,rx:-105,ry:175,rz:-70,w:9,h:7,s:.92,d:14},
  {x:-18,y:-27,z:-20,rx:150,ry:140,rz:85,w:7,h:8,s:.82,d:32},
  {x:20,y:26,z:-18,rx:-155,ry:-135,rz:-90,w:8,h:7,s:.82,d:42},
  {x:19,y:-25,z:-22,rx:-130,ry:160,rz:70,w:7,h:6,s:.76,d:52},
  {x:-20,y:24,z:-20,rx:135,ry:-150,rz:-85,w:7,h:7,s:.78,d:6},
  {x:-12,y:14,z:30,rx:210,ry:-90,rz:130,w:6,h:8,s:.85,d:24},
  {x:14,y:-12,z:30,rx:-195,ry:110,rz:-125,w:8,h:6,s:.85,d:38},
].map((s,i) => ({'--sx':s.x+'px','--sy':s.y+'px','--sz':s.z+'px','--srx':s.rx+'deg','--sry':s.ry+'deg','--srz':s.rz+'deg','--sw':s.w+'px','--sh':s.h+'px','--ss':s.s,'--sd':s.d+'ms','--sclip':shardShapes[i%shardShapes.length]}));
let gesture = null, placed = false, suppressClick = false, launchTimer, landTimer;
let pageZoom = 1;
let viewportObserver, viewportRaf;
const clamp = (value,min,max) => Math.max(min,Math.min(value,Math.max(min,max)));
function bounded(point) {
  const view=viewport.value;
  return {x:clamp(point.x,view.left+edge,view.left+view.width-launcherSize-edge),
    y:clamp(point.y,view.top+edge,view.top+view.height-launcherSize-edge)};
}
function defaultPosition() {
  const view=viewport.value;
  // 留出底部粘性提交栏高度，避免遮挡「预览并发起交班」和「数据来源/流程记录」按钮。
  return bounded({x:view.left+view.width-launcherSize-24,y:view.top+view.height-launcherSize-104});
}
function scheduleMeasureViewport() {
  if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(viewportRaf);
  if (typeof requestAnimationFrame === 'function') viewportRaf = requestAnimationFrame(measureViewport);
  else measureViewport();
}
function measureViewport() {
  pageZoom=Number.parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
  const visual=window.visualViewport;
  const next={left:(visual?.offsetLeft || 0)/pageZoom,top:(visual?.offsetTop || 0)/pageZoom,
    width:(visual?.width || window.innerWidth)/pageZoom,height:(visual?.height || window.innerHeight)/pageZoom};
  if (Object.keys(next).every(key=>next[key]===viewport.value[key])) return;
  viewport.value=next;
  position.value=placed && position.value ? bounded(position.value) : defaultPosition();
}
const floatingStyle = computed(() => position.value ? {left:position.value.x+'px',top:position.value.y+'px',right:'auto',bottom:'auto',
  '--ai-tilt-x':motion.value.y+'deg','--ai-tilt-y':motion.value.x+'deg','--ai-trail-angle':motion.value.angle+'deg','--ai-drag-energy':motion.value.speed} : {});
const labelRight = computed(() => position.value && position.value.x-viewport.value.left<160);
const panelStyle = computed(() => {
  if (!position.value) return {};
  const view=viewport.value, point=position.value;
  const width=Math.min(412,view.width-edge*2), height=Math.min(606,view.height-edge*2), gap=14;
  if (props.docked && !placed) {
    return {left:view.left+view.width-width-edge+'px',top:view.top+Math.max(edge,Math.min(72,view.height-height-edge))+'px',width:width+'px',height:height+'px',right:'auto',bottom:'auto'};
  }
  let x=point.x+launcherSize-width, y=point.y-height-gap;
  if (y<view.top+edge) {
    if (point.y+launcherSize+gap+height<=view.top+view.height-edge) y=point.y+launcherSize+gap;
    else {
      if (point.x+launcherSize+gap+width<=view.left+view.width-edge) x=point.x+launcherSize+gap;
      else if (point.x-width-gap>=view.left+edge) x=point.x-width-gap;
      y=point.y+(launcherSize-height)/2;
    }
  }
  const left=clamp(x,view.left+edge,view.left+view.width-width-edge), top=clamp(y,view.top+edge,view.top+view.height-height-edge);
  const ox=clamp(point.x+launcherSize/2-left,24,width-24), oy=clamp(point.y+launcherSize/2-top,24,height-24);
  return {left:left+'px',top:top+'px',width:width+'px',height:height+'px',right:'auto',bottom:'auto','--ai-panel-ox':ox+'px','--ai-panel-oy':oy+'px'};
});
function startDrag(event) {
  if (event.button!==0 || event.isPrimary===false || gesture || event.target.closest('.ai-icon-button')) return;
  const box=launcher.value.getBoundingClientRect();
  const x=event.clientX/pageZoom,y=event.clientY/pageZoom;
  gesture={id:event.pointerId,target:event.currentTarget,x,y,
    origin:position.value || {x:box.left/pageZoom,y:box.top/pageZoom},lastX:x,lastY:y,moved:false};
  suppressClick=false;pressing.value=true;
  event.currentTarget.setPointerCapture(event.pointerId);
}
function moveDrag(event) {
  if (!gesture || event.pointerId!==gesture.id) return;
  const x=event.clientX/pageZoom,y=event.clientY/pageZoom;
  const dx=x-gesture.x,dy=y-gesture.y;
  if (!gesture.moved && Math.hypot(dx,dy)<6) return;
  gesture.moved=true;dragging.value=true;placed=true;
  position.value=bounded({x:gesture.origin.x+dx,y:gesture.origin.y+dy});
  const stepX=x-gesture.lastX,stepY=y-gesture.lastY;
  if (stepX || stepY) motion.value={x:clamp(stepX*1.8,-28,28),y:clamp(-stepY*1.8,-28,28),angle:Math.atan2(stepY,stepX)*180/Math.PI,speed:clamp(Math.hypot(stepX,stepY)/18,0.25,1.4)};
  gesture.lastX=x;gesture.lastY=y;
}
function endDrag(event) {
  if (!gesture || (event && event.pointerId!==gesture.id)) return;
  const current=gesture;gesture=null;
  suppressClick=current.moved || event?.type!=='pointerup';
  dragging.value=false;pressing.value=false;
  motion.value={...motion.value,x:0,y:0,speed:0};
  if (current.target.hasPointerCapture(current.id)) current.target.releasePointerCapture(current.id);
  if (current.moved) {
    landing.value=true;clearTimeout(landTimer);
    landTimer=setTimeout(()=>{landing.value=false;},560);
  }
}
function activate(event) {
  // Pointer capture can dispatch click after a drag; keyboard activation remains available.
  if (suppressClick && event.detail!==0) { suppressClick=false;return; }
  suppressClick=false;launching.value=true;clearTimeout(launchTimer);
  launchTimer=setTimeout(()=>{launching.value=false;},720);
  toggle();
}
function moveByKey(event) {
  const directions={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
  if (event.key==='Home') { event.preventDefault();placed=false;position.value=defaultPosition();return; }
  if (!directions[event.key]) return;
  event.preventDefault();placed=true;
  const [x,y]=directions[event.key],step=event.shiftKey?40:16,point=position.value || defaultPosition();
  position.value=bounded({x:point.x+x*step,y:point.y+y*step});
}
onMounted(() => {
  measureViewport();
  viewportObserver=new ResizeObserver(scheduleMeasureViewport);
  viewportObserver.observe(document.documentElement);
  window.addEventListener('resize',scheduleMeasureViewport);
  window.addEventListener('blur',cancelDrag);
  window.visualViewport?.addEventListener('resize',scheduleMeasureViewport);
  window.visualViewport?.addEventListener('scroll',scheduleMeasureViewport);
});
function cancelDrag() { endDrag(); }
onBeforeUnmount(() => {
  endDrag();clearTimeout(launchTimer);clearTimeout(landTimer);if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(viewportRaf);
  viewportObserver?.disconnect();
  window.removeEventListener('resize',scheduleMeasureViewport);
  window.removeEventListener('blur',cancelDrag);
  window.visualViewport?.removeEventListener('resize',scheduleMeasureViewport);
  window.visualViewport?.removeEventListener('scroll',scheduleMeasureViewport);
});
let externalTrigger;
function toggleFrom(el) {externalTrigger=el;return toggle();}
defineExpose({toggleFrom,open});
async function toggle() {
  if (open.value) return close();
  open.value = true;
  loadPanel();
  await nextTick();
  if (!panelComponent.value) loadCloseButton.value?.focus();
}
async function close() {
  endDrag();
  open.value = false;
  await nextTick();
  (props.docked?externalTrigger:launcher.value)?.focus();
}
watch(() => props.suspended, value => { if (value) { endDrag();open.value = false;hovering.value=false; } });
</script>

<template>
  <aside v-show="!suspended && (!docked || open)" class="ai-assistant" :class="{'is-open':open,'is-dragging':dragging,'is-pressing':pressing,'is-launching':launching,'is-landing':landing,'label-right':labelRight,'is-compact':viewport.height>0 && viewport.height<450}" :style="floatingStyle" @keydown.esc.stop.prevent="close">
    <Transition name="ai-panel-morph">
    <component :is="panelComponent" v-if="panelComponent" v-show="open" :record="record" :active="open && !suspended" :compact="viewport.height>0 && viewport.height<450" :style="panelStyle"
      @close="close" @drag-start="startDrag" @drag-move="moveDrag" @drag-end="endDrag" />
    <section v-else-if="open" id="ops-ai-loading" class="ai-panel ai-panel-loading" :style="panelStyle" role="dialog" aria-label="值班助手" :aria-busy="panelLoading">
      <header><strong>值班助手</strong><button ref="loadCloseButton" type="button" aria-label="收起值班助手" @click="close">×</button></header>
      <p role="status">{{ panelLoadError || '正在加载助手…' }}</p>
      <button v-if="panelLoadError" class="button ghost" type="button" @click="loadPanel">重新加载</button>
    </section>
    </Transition>
    <button v-show="!docked" ref="launcher" type="button" class="ai-launcher" :class="{'is-active':orbActive}" :aria-expanded="open" aria-controls="ops-ai-panel" aria-describedby="ops-ai-move-hint" :aria-label="open?'收起值班助手':'打开值班助手'"
      @click="activate" @keydown="moveByKey" @pointerenter="hovering=$event.pointerType==='mouse'" @pointerleave="hovering=false" @pointerdown="startDrag" @pointermove="moveDrag" @pointerup="endDrag" @pointercancel="endDrag" @lostpointercapture="endDrag" @dragstart.prevent>
      <span class="ai-drag-trail" aria-hidden="true"></span><span class="ai-click-wave" aria-hidden="true"></span>
      <span class="ai-launcher-orb" aria-hidden="true">
        <span class="ai-orb-glass"></span>
        <span class="ai-breath-halo"></span>
        <span class="ai-crystal-stage">
          <span class="ai-crystal-breath">
            <span class="ai-tesseract">
              <span class="ai-cube-outer"><i v-for="face in tesseractFaces" :key="'o-'+face.name" class="ai-cube-face" :class="'face-'+face.name" :style="face.style"></i></span>
              <span class="ai-cube-inner"><i v-for="face in tesseractFaces" :key="'i-'+face.name" class="ai-cube-face" :class="'face-'+face.name" :style="face.style"></i></span>
            </span>
          </span>
        </span>
        <img class="ai-orb-shell" :src="orbTexture" width="60" height="60" alt="">
        <span v-if="orbActive" class="ai-shard-field"><b v-for="(shard,index) in shards" :key="index" class="ai-shard" :style="shard"></b></span>
      </span>
      <span class="ai-launcher-label" aria-hidden="true"><strong>值班助手</strong></span>
    </button>
    <span id="ops-ai-move-hint" class="ai-move-hint">拖动可移动位置；方向键微调，Home 恢复右下角。</span>
  </aside>
</template>

<style scoped>
.ai-assistant{position:fixed;right:24px;bottom:104px;z-index:70;font-family:inherit;color:#3f5675;--ai-blue:#3267df;--ai-muted:#6c809b;--ai-line:#e1e8f1;--ai-spring:cubic-bezier(.22,1,.36,1)}
.ai-assistant *{box-sizing:border-box}.ai-assistant button,.ai-assistant textarea{font:inherit}.ai-assistant button{cursor:pointer}.ai-assistant button:disabled{cursor:default;opacity:.5}.ai-assistant button:focus-visible,.ai-assistant summary:focus-visible{outline:2px solid var(--ai-blue);outline-offset:3px}.ai-assistant svg{fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
/* One persistent 3D sculpture: pause its rotations at idle instead of swapping to a bitmap. */
.ai-launcher{position:relative;z-index:1;display:grid;place-items:center;width:60px;height:60px;padding:0;border:0;border-radius:50%;background:transparent;color:#345f9f;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-tap-highlight-color:transparent;isolation:isolate;--ai-cube-speed:6.5s;--ai-outer-z:12.5px;--ai-inner-z:6.8px;--ai-shard-burst:.62;--ai-shard-opacity:0}
.ai-launcher-orb{position:relative;width:60px;height:60px;pointer-events:none;isolation:isolate}
/* Glass stays outside the sculpture's 3D context and never rotates, tilts or breathes. */
.ai-orb-glass{position:absolute;z-index:0;inset:3px;border-radius:50%;background:radial-gradient(ellipse at 34% 25%,#f6faffba 0%,#dce8f366 50%,#b2c7df8c 77%,#6c91bc94 100%);box-shadow:inset 0 1px 2px #fff,inset 0 -2px 4px #547ca647,0 2px 4px #3a5b7d1a}
.ai-orb-shell{position:absolute;z-index:3;inset:0;width:100%;height:100%;mask-image:radial-gradient(circle 30px at center,transparent 0 74%,#000 79%);-webkit-mask-image:radial-gradient(circle 30px at center,transparent 0 74%,#000 79%)}
.ai-breath-halo{position:absolute;z-index:1;inset:8px;border-radius:50%;background:radial-gradient(circle,#83b9ec80 0%,#a6d4f04d 40%,transparent 72%);opacity:.3;animation:ai-halo-breathe 4.4s ease-in-out infinite}
.ai-crystal-stage{position:absolute;z-index:2;inset:0;perspective:180px;isolation:isolate}
.ai-crystal-breath,.ai-tesseract{position:absolute;inset:0;transform-style:preserve-3d}
/* Only group transform and opacity breathe; cube rotations remain paused at idle. */
.ai-crystal-breath{animation:ai-crystal-breathe 4.4s ease-in-out infinite}
.ai-tesseract{transition:transform .26s var(--ai-spring)}
.ai-cube-outer,.ai-cube-inner{position:absolute;left:50%;top:50%;transform-style:preserve-3d}
.ai-cube-outer{width:25px;height:25px;margin:-12.5px 0 0 -12.5px;--tz:var(--ai-outer-z);--burst-depth:22px;transform:rotateX(-24deg) rotateY(45deg);animation:ai-cube-spin var(--ai-cube-speed) linear infinite;animation-play-state:paused}
.ai-cube-inner{width:13.6px;height:13.6px;margin:-6.8px 0 0 -6.8px;--tz:var(--ai-inner-z);--burst-depth:13px;transform:rotateX(-24deg) rotateY(45deg);animation:ai-cube-spin-rev calc(var(--ai-cube-speed) * .65) linear infinite;animation-play-state:paused}
.ai-cube-face{position:absolute;inset:0;border-radius:1.4px;backface-visibility:visible;transform:var(--face-axis) translateZ(var(--tz));transition:transform .36s var(--ai-spring)}
.ai-cube-outer .ai-cube-face{border:1.4px solid #345f9fed;border-top-color:#b4dcfff0;border-left-color:#649cd6ed;background:linear-gradient(135deg,#78afe459 0%,#527fb54d 42%,#345f9f66 100%);box-shadow:inset 0 1px 1px #eff9ffb3,inset 0 -1px 1px #29578466}
.ai-cube-inner .ai-cube-face{border:1px solid #32629ff2;border-top-color:#d2edff;border-left-color:#92c9f3ed;background:linear-gradient(135deg,#9dcffc99 0%,#6699cf8c 40%,#345f9fb3 100%);box-shadow:inset 0 1px 1px #f4fcffbf,inset 0 -1px 1px #264d7b66}
.ai-cube-face::before{content:"";position:absolute;inset:1px;border:1px solid #b5ddff38;border-radius:1px;background:linear-gradient(140deg,#ffffff4d,transparent 32%,transparent 66%,#82c4ff29);pointer-events:none}
.ai-cube-outer .face-back,.ai-cube-outer .face-left,.ai-cube-outer .face-bottom{background:linear-gradient(135deg,#7ea7d21f,#345f9f1a)}
.ai-launcher.is-active .ai-cube-outer,.ai-launcher.is-active .ai-cube-inner{animation-play-state:running}
.ai-launcher.is-active .ai-crystal-breath,.ai-launcher.is-active .ai-breath-halo{animation:none}
.ai-shard-field{position:absolute;z-index:4;left:50%;top:50%;width:0;height:0;perspective:180px;transform-style:preserve-3d;pointer-events:none}
.ai-shard{position:absolute;left:calc(var(--sw,7px) * -.5);top:calc(var(--sh,7px) * -.5);width:var(--sw,7px);height:var(--sh,7px);clip-path:var(--sclip);background:linear-gradient(135deg,#eef9ff,#8ebce4 32%,#527fb5b3 70%,#345f9f99);opacity:var(--ai-shard-opacity);transform:translate3d(calc(var(--sx) * var(--ai-shard-burst)),calc(var(--sy) * var(--ai-shard-burst)),calc(var(--sz) * var(--ai-shard-burst))) rotateX(calc(var(--srx) * var(--ai-shard-burst))) rotateY(calc(var(--sry) * var(--ai-shard-burst))) rotateZ(calc(var(--srz,45deg) * var(--ai-shard-burst))) scale(calc(.42 + var(--ss) * var(--ai-shard-burst)));transition:transform .42s var(--ai-spring) var(--sd,0ms),opacity .28s ease var(--sd,0ms)}
.ai-launcher-label{position:absolute;right:72px;top:12px;width:max-content;padding:9px 12px;border:1px solid #d3e0f1;border-radius:10px;background:#fffffff2;box-shadow:0 5px 20px #233c641a;color:#29466e;opacity:0;transform:translateX(6px) scale(.96);transition:opacity .2s,transform .22s var(--ai-spring);pointer-events:none;white-space:nowrap;text-align:left}.label-right .ai-launcher-label{left:72px;right:auto;transform:translateX(-6px) scale(.96)}.ai-launcher strong{display:block;font-size:12px;font-weight:600}.ai-launcher:focus-visible .ai-launcher-label{opacity:1;transform:translateX(0) scale(1)}
@media(hover:hover) and (pointer:fine){.ai-launcher:hover{cursor:grab}.ai-launcher:hover .ai-launcher-label{opacity:1;transform:translateX(0) scale(1)}}
.ai-click-wave{position:absolute;inset:1px;border:1.5px solid #8cb7df;border-radius:50%;opacity:0;pointer-events:none}
.is-pressing:not(.is-dragging) .ai-tesseract{transform:scale(.88)}
.is-dragging .ai-launcher{cursor:grabbing;--ai-cube-speed:2.4s;--ai-outer-z:18px;--ai-inner-z:10px;--ai-shard-burst:calc(.96 + var(--ai-drag-energy,0.4) * .32);--ai-shard-opacity:1}
.is-dragging .ai-tesseract{transform:rotateX(var(--ai-tilt-x,0deg)) rotateY(var(--ai-tilt-y,0deg));transition:transform .05s linear}
.is-dragging .ai-cube-face{transform:var(--face-axis) translateZ(var(--tz)) rotateX(var(--frx)) rotateY(var(--fry)) rotateZ(var(--frz))}
.is-dragging .ai-launcher .ai-launcher-label{opacity:0}
.is-launching .ai-click-wave{animation:ai-tesseract-wave .7s var(--ai-spring)}
.is-launching .ai-tesseract{animation:ai-tesseract-pulse .72s var(--ai-spring)}
.is-launching .ai-cube-face{animation:ai-face-shatter .72s var(--ai-spring)}
.is-launching .ai-shard{animation:ai-shard-explode .72s var(--ai-spring) var(--sd,0ms)}
.is-landing .ai-tesseract{animation:ai-tesseract-land .56s var(--ai-spring)}
.ai-drag-trail{position:absolute;z-index:-1;right:50%;top:18px;width:96px;height:24px;border-radius:50%;background:linear-gradient(90deg,transparent,#527fb52b 38%,#83b9e673);filter:blur(4px);opacity:0;transform-origin:right center;transform:rotate(var(--ai-trail-angle,0deg)) scaleX(calc(.7 + var(--ai-drag-energy,0.3) * .5));pointer-events:none;transition:opacity .2s,transform .08s linear}
.is-dragging .ai-drag-trail{opacity:1}
.ai-move-hint{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
@keyframes ai-crystal-breathe{0%,100%{transform:scale(.91);opacity:.78}50%{transform:scale(1.055);opacity:1}}
@keyframes ai-halo-breathe{0%,100%{transform:scale(.82);opacity:.12}50%{transform:scale(1.18);opacity:.62}}
@keyframes ai-cube-spin{0%{transform:rotateX(-24deg) rotateY(45deg) rotateZ(0deg)}100%{transform:rotateX(336deg) rotateY(405deg) rotateZ(360deg)}}
@keyframes ai-cube-spin-rev{0%{transform:rotateX(-24deg) rotateY(45deg) rotateZ(0deg)}100%{transform:rotateX(-384deg) rotateY(-315deg) rotateZ(-360deg)}}
@keyframes ai-tesseract-wave{0%{opacity:.88;transform:scale(.8)}100%{opacity:0;transform:scale(1.88)}}
@keyframes ai-tesseract-pulse{0%{transform:scale(.84)}32%{transform:scale(1.12)}68%{transform:scale(.96)}100%{transform:scale(1)}}
@keyframes ai-face-shatter{0%,100%{transform:var(--face-axis) translateZ(var(--tz))}34%{transform:var(--face-axis) translateZ(var(--burst-depth)) rotateX(var(--frx)) rotateY(var(--fry)) rotateZ(var(--frz))}72%{transform:var(--face-axis) translateZ(calc(var(--tz) * .85))}}
@keyframes ai-shard-explode{0%{opacity:0;transform:translate3d(0,0,0) scale(.3)}36%{opacity:1;transform:translate3d(calc(var(--sx) * 1.32),calc(var(--sy) * 1.32),calc(var(--sz) * 1.32)) rotateX(var(--srx)) rotateY(var(--sry)) rotateZ(var(--srz,45deg)) scale(var(--ss))}76%{opacity:.6;transform:translate3d(calc(var(--sx) * -.12),calc(var(--sy) * -.12),0) scale(.45)}100%{opacity:0;transform:translate3d(0,0,0) scale(.25)}}
@keyframes ai-tesseract-land{0%{transform:scale(1.1)}42%{transform:scale(.92)}75%{transform:scale(1.03)}100%{transform:scale(1)}}
.ai-panel{position:fixed;z-index:2;right:24px;bottom:94px;width:412px;height:min(606px,calc(var(--app-viewport-height) - 114px));min-height:0;display:flex;flex-direction:column;overflow:hidden;border:1px solid #cfdced;border-radius:14px;background:#fff;box-shadow:0 16px 46px #1d355829,0 2px 10px #1d35580d;transform-origin:var(--ai-panel-ox,calc(100% - 30px)) var(--ai-panel-oy,100%)}
.ai-panel-morph-enter-active{animation:ai-panel-in .38s var(--ai-spring)}
.ai-panel-morph-leave-active{animation:ai-panel-out .24s cubic-bezier(.4,0,.6,1);pointer-events:none}
@keyframes ai-panel-in{0%{opacity:0;transform:scale(.32) translateY(18px)}60%{opacity:1}100%{opacity:1;transform:scale(1) translateY(0)}}
@keyframes ai-panel-out{0%{opacity:1;transform:scale(1) translateY(0)}100%{opacity:0;transform:scale(.38) translateY(14px)}}
.ai-panel-loading{padding:16px}.ai-panel-loading header{display:flex;align-items:center;justify-content:space-between}.ai-panel-loading header button{border:0;background:none;font-size:24px;color:#7890ad}.ai-panel-loading p{margin:20px 0;font-size:13px}.ai-panel-loading>.button{align-self:flex-start}
@media(max-width:600px){.ai-assistant{right:12px;bottom:max(12px,env(safe-area-inset-bottom))}}
@media(prefers-reduced-motion:reduce){.ai-assistant *,.ai-assistant *::before,.ai-assistant *::after{animation:none!important;transition:none!important}.ai-crystal-breath,.ai-tesseract{transform:none!important;opacity:1!important}.ai-click-wave,.ai-drag-trail,.ai-shard-field,.ai-breath-halo{display:none!important}}
</style>
