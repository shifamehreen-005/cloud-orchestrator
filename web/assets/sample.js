// Made-up data for "Try a sample". Nothing here talks to a server.

const PHOTOS = { action: "storage.create_bucket", name: "photos", label: "A place for photos", short: "photos", why: "Holds the pictures people upload.", service: "Cloud Storage", cost: "free", cost_text: "may cost a little as it fills up" };
const LIST = { action: "firestore.create_db", name: "db", label: "A list of items", short: "records", why: "Remembers what was found, where and when.", service: "Firestore", cost: "low", cost_text: "may cost a little with heavy use" };
const ALERT = { action: "pubsub.create_topic", name: "found", label: "An alert", short: "alerts", why: "Sends a message when something is found.", service: "Pub/Sub", cost: "free", cost_text: "may cost a little with heavy use" };

const make = (prefix, ...pieces) => pieces.map((p, i) => ({ ...p, id: `sample-${i + 1}`, name: `${prefix}-${p.name}` }));

export const IDEAS = [
  {
    name: "Dorm lost-and-found",
    text: "I'm making a lost-and-found for my dorm. I need a place for photos, a list of items, and an alert when something is found.",
    pieces: make("dorm", PHOTOS, LIST, ALERT),
  },
  {
    name: "Club sign-up list",
    text: "I need somewhere to keep sign-ups for my club, and an alert when someone new joins.",
    pieces: make("club",
      { ...LIST, label: "A list of sign-ups", why: "Remembers who signed up and when." },
      { ...ALERT, name: "joined", why: "Sends a message when someone joins." }),
  },
  {
    name: "Photo album",
    text: "I want a private place to keep photos for my app.",
    pieces: make("album", PHOTOS),
  },
];
