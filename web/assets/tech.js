// "Watch it work": one sentence travels from you to your cloud.

const IDLE = "Follow one sentence from you to your cloud.";
const SCENES = [
  [0, 'You: "I need a place for photos."'],
  [1, 'Planner: "That\'s a storage bucket. Here\'s a plan."'],
  [2, 'Guard: "Name, project and cost look fine."'],
  [0, 'You: "Yes, build it."'],
  [3, 'Worker: "Building the bucket now."'],
  [4, "Done. It's in your Google Cloud."],
];

export function mount() {
  const button = document.getElementById("play");
  const caption = document.getElementById("caption");
  const stops = [...document.querySelectorAll(".stop")];
  let timer = 0;

  const show = (at) => {
    const [who, words] = SCENES[at] || [-1, IDLE];
    stops.forEach((stop, i) => {
      stop.classList.toggle("on", i === who);
      stop.querySelector(".blob")?.classList.toggle("busy", i === who);
    });
    caption.textContent = words;
    button.textContent = SCENES[at] ? "Start again" : "Watch it work";
  };
  button.addEventListener("click", () => {
    clearInterval(timer);
    let at = 0;
    show(at);
    timer = setInterval(() => {
      at += 1;
      show(at);
      if (at >= SCENES.length) clearInterval(timer);
    }, 2200);
  });
  return () => clearInterval(timer);
}
