// Ступінчастий графік одного ряду: значення діє до наступної зміни.
import { element } from "./ui.js";

const SIZE = { width: 640, height: 170, left: 44, right: 12, top: 10, bottom: 24 };
const svg = (tag, attributes) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
};
const label = (seconds) => new Date(seconds * 1000).toLocaleString("uk", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export function stepChart(host, points, unit, name) {
  const key = JSON.stringify(points);
  if (host.dataset.key === key) return; // без змін не перемальовуємо, щоб не зникала підказка
  host.dataset.key = key;
  if (points.length < 2) return host.replaceChildren(element("p", { className: "muted", textContent: "Графік з'явиться після двох прогнозів." }));
  const { width, height, left, right, top, bottom } = SIZE;
  const [first, last] = [points[0].x, points.at(-1).x];
  const highest = Math.max(...points.map((p) => p.y)) * 1.15;
  const x = (value) => left + ((value - first) / (last - first)) * (width - left - right);
  const y = (value) => top + (1 - value / highest) * (height - top - bottom);
  const picture = svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": `${name}: від ${points[0].y} до ${points.at(-1).y} ${unit}` });
  for (const part of [0, 0.5, 1]) {
    const value = (highest / 1.15) * part;
    picture.append(svg("line", { x1: left, x2: width - right, y1: y(value), y2: y(value), stroke: "#e3e8ed" }));
    const text = svg("text", { x: left - 6, y: y(value) + 4, "text-anchor": "end" });
    text.textContent = value.toLocaleString("uk", { maximumFractionDigits: 2 });
    picture.append(text);
  }
  for (const [value, anchor] of [[first, "start"], [last, "end"]]) {
    const text = svg("text", { x: x(value), y: height - 6, "text-anchor": anchor });
    text.textContent = label(value);
    picture.append(text);
  }
  const path = points.map((p, i) => (i ? `H${x(p.x)}V${y(p.y)}` : `M${x(p.x)} ${y(p.y)}`)).join("");
  const marker = svg("circle", { r: 4, fill: "#1c66c4", visibility: "hidden" });
  picture.append(svg("path", { d: path, fill: "none", stroke: "#1c66c4", "stroke-width": 2 }), marker);
  const tip = element("div", { className: "tip", hidden: true });
  picture.onpointermove = (event) => {
    const box = picture.getBoundingClientRect();
    const position = ((event.clientX - box.left) / box.width) * width;
    const point = points.reduce((best, p) => (Math.abs(x(p.x) - position) < Math.abs(x(best.x) - position) ? p : best));
    marker.setAttribute("cx", x(point.x));
    marker.setAttribute("cy", y(point.y));
    marker.setAttribute("visibility", "visible");
    tip.textContent = `${label(point.x)}: ${point.y.toLocaleString("uk", { maximumFractionDigits: 2 })} ${unit}`;
    tip.style.left = `${(x(point.x) / width) * 100}%`;
    tip.style.top = `${(y(point.y) / height) * 100}%`;
    tip.hidden = false;
  };
  picture.onpointerleave = () => { tip.hidden = true; marker.setAttribute("visibility", "hidden"); };
  host.replaceChildren(picture, tip);
}
