// Made-up data for "Try a sample". Nothing here talks to a server.

export const SAMPLE_COST = "Cost: usually $0 for a small test, within Google's monthly free limits. When you're done, remove everything so you don't keep paying.";
const YOU_SEND = " Your app still has to send the email or text.";

const PHOTOS = { action: "storage.create_bucket", name: "photos", label: "A place for photos", short: "photos", why: "Holds the pictures people upload.", service: "Cloud Storage", cost: "free", cost_text: "usually $0 for a small test" };
const LIST = { action: "firestore.create_db", name: "db", label: "A list of items", short: "records", why: "Remembers what was found, where and when.", service: "Firestore", cost: "low", cost_text: "usually $0, more with heavy use" };
const ALERT = { action: "pubsub.create_topic", name: "found", label: "An alert", short: "alerts", why: `When something is found, it passes a message along.${YOU_SEND}`, service: "Pub/Sub", cost: "free", cost_text: "usually $0 for a small test" };

const PAGE = { action: "monitoring.create_dashboard", name: "status", label: "A status page", short: "status", why: "Shows whether everything is working.", service: "Cloud Monitoring", cost: "free", cost_text: "usually $0 for a small test" };

// `needs` holds the places of the pieces that are built first.
const make = (prefix, ...pieces) => pieces.map((p, i) => ({ ...p, id: `sample-${i + 1}`, name: `${prefix}-${p.name}`, needs: (p.needs || []).map((n) => `sample-${n}`) }));

export const IDEAS = [
  {
    name: "Dorm lost-and-found",
    text: "I'm making a lost-and-found for my dorm. I need a place for photos, a list of items, an alert when something is found, and a page that shows if it all works.",
    pieces: make("dorm", PHOTOS, LIST, ALERT, { ...PAGE, needs: [1, 2, 3] }),
  },
  {
    name: "Club sign-up list",
    text: "I need somewhere to keep sign-ups for my club, and an alert when someone new joins.",
    pieces: make("club",
      { ...LIST, label: "A list of sign-ups", why: "Remembers who signed up and when." },
      { ...ALERT, name: "joined", why: `When someone joins, it passes a message along.${YOU_SEND}` }),
  },
  {
    name: "Photo album",
    text: "I want a private place to keep photos for my app.",
    pieces: make("album", PHOTOS),
  },
];
