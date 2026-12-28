const roomColors=['#3474c8','#91b5e5','#5ca895','#b294cf','#c89455','#7195a8'];
// 当系统检测到 3 个机房均有流量（percent > 0）时，自动启用高辨识度三色方案：深海蓝 / 翡翠绿 / 琥珀橙。
export const threeRoomColors=['#2e6fd1','#28a37e','#e08a2c'];

export function activeTrafficRoomCount(flows) {
  if (!Array.isArray(flows)) return 0;
  return flows.filter(flow => typeof flow?.percent === 'number' && Number.isFinite(flow.percent) && flow.percent > 0).length;
}

export function isThreeRoomActive(flows) {
  return activeTrafficRoomCount(flows) === 3;
}

export function trafficRoomColor(index, flows) {
  if (isThreeRoomActive(flows)) {
    const flow = flows[index];
    if (typeof flow?.percent === 'number' && flow.percent > 0) {
      let activeIndex = 0;
      for (let i = 0; i < index; i += 1) {
        if (typeof flows[i]?.percent === 'number' && flows[i].percent > 0) activeIndex += 1;
      }
      return threeRoomColors[activeIndex % threeRoomColors.length];
    }
    return '#b5c2d1';
  }
  return roomColors[isLoneSecondaryRoom(flows) ? 1 : index % roomColors.length];
}
const shortRoomName=room=>room.replace(/^[a-z]{2}-(?=.)/i,'');

export function trafficRoomLabels(flows) {
  const names=flows.map(flow=>shortRoomName(flow.room));
  const counts=new Map();
  for (const name of names) {
    const key=name.toUpperCase();
    counts.set(key,(counts.get(key) || 0)+1);
  }
  return names.map((name,index)=>counts.get(name.toUpperCase())>1 ? flows[index].room : name);
}

const roomPositions=new Map([['DB',-1],['NFX',1],['MP',2]]);
function roomPosition(room) {
  return roomPositions.get(shortRoomName(room).toUpperCase()) ?? 0;
}
export function compareTrafficFlows(a,b) {
  const left=roomPosition(a.room), right=roomPosition(b.room);
  if (left===right && left!==0) return a.room.localeCompare(b.room,'en');
  return left-right;
}
export function isLoneSecondaryRoom(flows) {
  if (flows.length!==1) return false;
  const position=roomPosition(flows[0].room);
  return position===1 || position===2;
}

// 将卡片均分到尽量少的行，每行最多 maxColumns 张；12 栏兼容 1/2/3/4 张。
export function trafficCardSpans(count, maxColumns) {
  if (!count) return [];
  const rowCount = Math.ceil(count / maxColumns);
  const perRow = Math.floor(count / rowCount), extra = count % rowCount;
  return Array.from({length:rowCount}, (_, index) =>
    Array(perRow + (index < extra ? 1 : 0)).fill(12 / (perRow + (index < extra ? 1 : 0)))
  ).flat();
}
