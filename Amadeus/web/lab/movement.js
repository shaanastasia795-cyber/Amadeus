// V3 floor plan in Blender metres, +Y toward the workbench. Each row is
// [minX, maxX, minY, maxY] before adding the player's radius. The bounds
// include things at eye level, but leave the floor cables and slippers walkable.
const RADIUS = .20, ACTOR_CLEARANCE = .62, EPS = 1e-8;
const obstacles = [
  [-3, -2.48, 0, 8], [2.48, 3, 0, 8], [-3, 3, -1, .08], [-3, 3, 7.335, 8],
  [-2.48, -2.29, .08, 1.14], [-2.01, -.92, .08, .18], // doors
  [-.98, -.74, .22, .40], [-.72, 1.58, .08, .73], [-.62, -.32, .73, .87],
  [1.76, 2.15, .08, .31], [2.12, 2.48, .25, .70], // fuse box and curtain
  [-1.92, -1.47, .85, 1.33], [-2.48, -1.62, 1.19, 3.24], // panda, couch
  [-1.28, -.63, 1.51, 2.76], // tea table
  [1.71, 2.22, 1.13, 1.66], [2.00, 2.48, 1.94, 2.60], // fan, moving voile
  [1.67, 2.48, 2.68, 4.31], [1.12, 1.72, 3.37, 3.94], // desk, folding chair
  [-2.48, -1.54, 3.40, 4.11], [-1.78, -1.28, 3.79, 4.37], [-1.34, -.98, 4.05, 4.45],
  [-2.48, -1.54, 4.34, 4.65], [1.54, 2.48, 4.34, 4.65], // partition
  [-2.21, -.95, 4.63, 5.38], [1.78, 2.34, 4.62, 5.29], // boxes
  [-1.10, -.41, 4.81, 5.54], // swivel chair
  [-2.48, -1.93, 5.57, 7.24], [1.92, 2.48, 5.23, 6.98], // shelves
  [-1.66, 1.66, 5.80, 6.73], [.02, .91, 5.70, 5.80], // workbench, oven door
  [1.25, 2.08, 6.53, 7.32],
];

export function canStand(x, y, actorX, actorY) {
  if (!(x > -2.48 && x < 2.48 && y > .08 && y < 7.335)) return false;
  if (Math.hypot(x - actorX, y - actorY) < ACTOR_CLEARANCE - EPS) return false;
  for (const [left, right, front, back] of obstacles) {
    const dx = Math.max(left - x, 0, x - right);
    const dy = Math.max(front - y, 0, y - back);
    if (dx * dx + dy * dy < RADIUS * RADIUS - EPS) return false;
  }
  return true;
}

// Sweep the player disc against the flat faces and circular corners. Testing
// the entire segment also catches thin objects when a slow frame spans them.
function slide(x, y, dx, dy, actorX, actorY) {
  for (let contact = 0; contact < 4; contact++) {
    const length = Math.hypot(dx, dy);
    if (length < EPS) break;
    const ux = dx / length, uy = dy / length;
    let distance = length, nx = 0, ny = 0;

    function circle(cx, cy, radius) {
      const ax = cx - x, ay = cy - y;
      const along = ax * ux + ay * uy;
      const across = ax * uy - ay * ux;
      if (along <= 0 || Math.abs(across) >= radius) return;
      const hit = along - Math.sqrt(radius * radius - across * across);
      if (hit < distance) {
        distance = Math.max(hit, 0);
        nx = (ux * hit - ax) / radius;
        ny = (uy * hit - ay) / radius;
      }
    }

    circle(actorX, actorY, ACTOR_CLEARANCE);
    for (const [left, right, front, back] of obstacles) {
      if (Math.max(x, x + dx) < left - RADIUS || Math.min(x, x + dx) > right + RADIUS ||
          Math.max(y, y + dy) < front - RADIUS || Math.min(y, y + dy) > back + RADIUS) continue;
      if (ux) {
        const t = ((ux > 0 ? left - RADIUS : right + RADIUS) - x) / ux;
        if (t >= -EPS && t < distance && y + t * uy >= front && y + t * uy <= back) {
          distance = Math.max(0, t);
          nx = -Math.sign(ux);
          ny = 0;
        }
      }
      if (uy) {
        const t = ((uy > 0 ? front - RADIUS : back + RADIUS) - y) / uy;
        if (t >= -EPS && t < distance && x + t * ux >= left && x + t * ux <= right) {
          distance = Math.max(0, t);
          nx = 0;
          ny = -Math.sign(uy);
        }
      }
      circle(left, front, RADIUS);
      circle(left, back, RADIUS);
      circle(right, front, RADIUS);
      circle(right, back, RADIUS);
    }
    if (distance === length) return [x + dx, y + dy];
    x += ux * Math.max(0, distance - EPS);
    y += uy * Math.max(0, distance - EPS);
    // Keep the tangential velocity. A second face can stop a slide in a corner.
    const normal = ux * nx + uy * ny;
    dx = (length - distance) * (ux - normal * nx);
    dy = (length - distance) * (uy - normal * ny);
  }
  return [x, y];
}

export function move(x, y, dx, dy, actorX, actorY) {
  // Reapply the intended direction on bends even at low frame rates.
  const steps = Math.min(64, Math.ceil(Math.hypot(dx, dy) / .035));
  for (let i = 0; i < steps; i++) {
    [x, y] = slide(x, y, dx / steps, dy / steps, actorX, actorY);
  }
  return [x, y];
}
