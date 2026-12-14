import { useState, useRef, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowRight,
  Video,
  Plus,
  Camera,
  Mic,
  BadgeCheck,
  CheckCheck,
  ShieldCheck,
  Clock3,
  CreditCard,
  Trash2,
  X,
  Phone,
  Download,
  Bell,
  ScanSearch,
  Calculator,
  FileText,
} from "lucide-react";
import { assets } from "./config/assets";
import "@fontsource-variable/dm-sans";
import "@fontsource/jetbrains-mono/400.css";
import "./style.css";

function AssetSlot({ slotId }: { slotId: keyof typeof assets }) {
  const a = assets[slotId];
  return (
    <span className={"asset " + slotId} style={{ aspectRatio: a.aspectRatio }}>
      {a.ready ? <img src={a.filePath} alt={a.description} /> : a.copy}
    </span>
  );
}
const stores = ["Amazon.in", "Flipkart", "Croma", "Reliance Digital"];
const product = "iPhone 16 · 128GB · Black";
const bank = "HDFC Credit";
const message = "iPhone 16 128GB black, pincode 628001, HDFC credit";
const links = [
  ["how", "How it works"],
  ["stores", "Retailers"],
  ["math", "Bank offers"],
  ["privacy", "Privacy & safety"],
];
const money = (n: number) => "₹" + n.toLocaleString("en-IN");
const number = import.meta.env.VITE_WHATSAPP_NUMBER;
const scenes = [
  {
    art: "PHONE",
    name: "iPhone 16",
    variant: "128 GB · Ultramarine",
    card: "HDFC",
    save: 5000,
    glow: "#329dff",
  },
  {
    art: "LAPTOP",
    name: "MacBook Air M3",
    variant: "16 GB · Silver",
    card: "ICICI",
    save: 6000,
    glow: "#ad71fb",
  },
  {
    art: "AUDIO",
    name: "Headphones",
    variant: "Wireless · Orange",
    card: "HDFC",
    save: 1200,
    glow: "#ff853a",
  },
  {
    art: "WATCH",
    name: "Smartwatch",
    variant: "Sport band · Mint",
    card: "SBI",
    save: 1500,
    glow: "#42dbad",
  },
  {
    art: "BUDS",
    name: "Earbuds",
    variant: "Wireless · White",
    card: "HDFC",
    save: 600,
    glow: "#fd549d",
  },
  {
    art: "CAMERA",
    name: "Camera",
    variant: "Mirrorless · Silver",
    card: "SBI",
    save: 4500,
    glow: "#ffbe19",
  },
] as const;

function Showcase() {
  const [index, setIndex] = useState(0);
  const phase = useRef(0);
  const [visible, setVisible] = useState(false);
  const [reduced, setReduced] = useState(
    () => matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const gallery = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(media.matches);
    media.addEventListener("change", update);
    let onscreen = false;
    const sync = () => setVisible(onscreen && !document.hidden);
    const observer = new IntersectionObserver(
      ([entry]) => {
        onscreen = entry.intersectionRatio >= 0.15;
        sync();
      },
      { threshold: 0.15 },
    );
    observer.observe(gallery.current!);
    document.addEventListener("visibilitychange", sync);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      media.removeEventListener("change", update);
    };
  }, []);
  const running = visible && !reduced;
  useEffect(() => {
    if (!running) return;
    const count = scenes.length;
    const cards =
      gallery.current!.querySelectorAll<HTMLElement>(".product-slide");
    let frame: number;
    let lastTime: number | undefined;
    let active = Math.round(phase.current) % count;

    function rotate(time: number) {
      const elapsed = lastTime === undefined ? 0 : time - lastTime;
      lastTime = time;
      phase.current = (phase.current + elapsed / 3000) % count;

      // Slow the whole ring as a product reaches the front without stopping it.
      const turn = 2 * Math.PI;
      const position =
        phase.current - (0.82 * Math.sin(phase.current * turn)) / turn;
      cards.forEach((card, i) => {
        const angle = ((i - position) * turn) / count;
        const depth = 1 - Math.cos(angle);
        const front = Math.max(0, 1 - 2 * depth);
        const x = Math.sin(angle) * (69 + 19 * depth + 14 * front * front);
        const scale = 1 / (1 + 2.1 * depth);
        card.style.transform = `translate3d(${x}%, ${-5 * depth}%, 0) scale(${scale})`;
        card.style.zIndex = String(201 - Math.round(100 * depth));
        card.style.filter = `blur(${Math.min(18, depth * depth * 12).toFixed(1)}px)`;
      });

      const nearest = Math.round(position) % count;
      if (active !== nearest) {
        active = nearest;
        setIndex(nearest);
      }
      frame = requestAnimationFrame(rotate);
    }
    frame = requestAnimationFrame(rotate);
    return () => cancelAnimationFrame(frame);
  }, [running]);
  const scene = scenes[index];
  return (
    <div
      ref={gallery}
      className={running ? "showcase playing" : "showcase still"}
    >
      <div className="gallery">
        <div className="aura" style={{ color: scene.glow }} />
        {scenes.map((item, i) => {
          const offset = (i - index + scenes.length) % scenes.length;
          return (
            <figure
              className="product-slide"
              key={item.art}
              data-position={offset === scenes.length - 1 ? -1 : offset}
              aria-hidden={offset !== 0}
            >
              <img src={assets[item.art].filePath} alt="" />
              <figcaption>
                {item.name}
                <small>{item.variant}</small>
              </figcaption>
            </figure>
          );
        })}
        <div className="offer">
          <div>
            <Bell size={18} /> Price alert
          </div>
          <strong>{money(scene.save)} off</strong>
          {scene.card} {index === 1 ? "Debit" : "Credit"} · Instant
          <svg key={index} viewBox="0 0 200 55">
            <path
              pathLength="1"
              d="M0 8 L30 8 36 20 63 20 71 14 100 14 113 32 139 32 150 45 193 45"
              stroke="#1769ff"
              strokeWidth="3"
              fill="none"
            />
            <circle cx="193" cy="45" r="5" fill="#1769ff" />
          </svg>
        </div>
      </div>
    </div>
  );
}

function WhatsAppLogo() {
  return (
    <svg
      className="whatsapp"
      aria-hidden="true"
      width="1.3em"
      height="1.3em"
      viewBox="0 0 24 24"
      fill="currentColor"
    >
      <path
        fillRule="evenodd"
        d="M12.04 0a11.9 11.9 0 0 0-10.3 17.85L0 24l6.32-1.66A11.91 11.91 0 1 0 12.04 0Zm0 2.02a9.89 9.89 0 1 1-5.4 18.18l-3.7.97 1-3.6a9.89 9.89 0 0 1 8.1-15.55Z"
      />
      <path d="M17.47 14.38c-.3-.15-1.76-.87-2.03-.97-.27-.1-.47-.15-.67.15-.2.3-.77.97-.94 1.17-.17.2-.35.22-.65.07-1.74-.87-2.9-1.55-4.05-3.52-.31-.53.31-.49.89-1.64.1-.2.05-.37-.03-.52-.07-.15-.67-1.61-.91-2.21-.24-.58-.49-.5-.67-.51h-.57c-.2 0-.52.07-.79.37-.27.3-1.04 1.02-1.04 2.48s1.07 2.88 1.21 3.08c.15.2 2.1 3.2 5.08 4.49 1.89.82 2.63.89 3.57.75.58-.09 1.76-.72 2.01-1.42.25-.69.25-1.29.17-1.41-.07-.13-.27-.2-.57-.36Z" />
    </svg>
  );
}
const delays = [1100, 1250, 1900, 1400, 2700, 1300, 1250, 5100, 520];

function PhoneDemo({
  rows,
  report,
}: {
  rows: { store: string; effective: number; discount: number }[];
  report: () => void;
}) {
  const phone = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState(0);
  const [inView, setInView] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false;
    function sync() {
      setReduced(media.matches);
      setPlaying(visible && !media.matches && !document.hidden);
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        visible = entry.isIntersecting;
        setInView(visible);
        sync();
      },
      { threshold: 0 },
    );
    observer.observe(phone.current!);
    media.addEventListener("change", sync);
    document.addEventListener("visibilitychange", sync);
    sync();
    return () => {
      observer.disconnect();
      media.removeEventListener("change", sync);
      document.removeEventListener("visibilitychange", sync);
    };
  }, []);
  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(
      () => setStep((step + 1) % delays.length),
      delays[step],
    );
    return () => clearTimeout(timer);
  }, [step, playing]);
  const phase = reduced ? 7 : step;
  const typing = [1, 3, 6].includes(phase);
  const dots = (
    <div className="bubble dots" aria-hidden="true">
      <i />
      <i />
      <i />
    </div>
  );
  const ticks = (
    <time>
      9:40 <CheckCheck size={15} color="#178cca" />
    </time>
  );
  return (
    <section id="sample" className="phone-demo">
      <div className="wrap demo-layout">
        <div className="demo-copy">
          <h2>
            From a message
            <br />
            to a better deal
          </h2>
          <p>
            Tell DealMate what you’re shopping for and which card you use. See
            all four prices in one WhatsApp reply, then set an alert for your
            target price.
          </p>
          <button className="pill" onClick={report}>
            View sample results <ArrowRight size={18} />
          </button>
        </div>
        <div
          ref={phone}
          className={inView ? "iphone in-view" : "iphone"}
          role="group"
          aria-label="Sample WhatsApp conversation"
        >
          <div className="phone-screen">
            <div className="ios" aria-hidden="true">
              9:41
              <div />
              <span>
                <svg viewBox="0 0 78 16" fill="currentColor">
                  {[5,8,11,14].map((h,i)=>(
                    <rect key={h} x={i*5} y={15-h} width="3.7" height={h} rx="1"/>
                  ))}
                  <path d="M23 5a14 14 0 0 1 20 0l-2.2 2.3a11 11 0 0 0-15.6 0zm3.8 3.8a8.8 8.8 0 0 1 12.4 0L37 11a5.7 5.7 0 0 0-8 0zm3.7 3.8a3.5 3.5 0 0 1 5 0L33 15.2z"/>
                  <rect x="47" y=".5" width="28" height="15" rx="4.5" opacity=".28"/>
                  <rect x="47" y=".5" width="24" height="15" rx="4"/>
                  <path d="M76 5.5q3 2.5 0 5z" opacity=".5"/>
                  <text x="60.5" y="12.2" fill="white" textAnchor="middle" fontSize="12" fontWeight="800">86</text>
                </svg>
              </span>
            </div>
            <div className="phone-top">
              <AssetSlot slotId="BRAND_LOGO" />
              <div>
                DealMate <BadgeCheck size={15} color="white" fill="#1a92ed" />
                <small>{typing ? "typing…" : "online"}</small>
              </div>
              <Video size={21} />
              <Phone size={18} />
            </div>
            <div className="thread">
              <div className="day">Today</div>
              <div className={phase === 8 ? "messages restarting" : "messages"}>
                <div className="bubble mine">
                  Best price for an iPhone 16?{ticks}
                </div>
                {phase === 1 && dots}
                {phase >= 2 && (
                  <div className="bubble">
                    Which storage size, colour and pincode? Any bank card to
                    check?
                  </div>
                )}
                {phase >= 3 && (
                  <div className="bubble mine">
                    128GB, black. 628001. I’ve got an HDFC credit card.{ticks}
                  </div>
                )}
                {phase === 3 && dots}
                {phase >= 4 && (
                  <div className="bubble quote">
                    <strong>
                      {rows[0].store} wins at {money(rows[0].effective)}
                    </strong>
                    <div>
                      Includes {money(rows[0].discount)} instant discount.
                    </div>
                    {rows.map((row) => (
                      <div className="price-line" key={row.store}>
                        {row.store}
                        <span>{money(row.effective)}</span>
                      </div>
                    ))}
                    <small>Checked at 9:41 IST · Sample</small>
                  </div>
                )}
                {phase >= 5 && (
                  <div className="bubble mine">
                    Alert me under ₹60,000.
                    <time>
                      9:41 <CheckCheck size={15} color="#178cca" />
                    </time>
                  </div>
                )}
                {phase === 6 && dots}
                {phase >= 7 && (
                  <div className="bubble">
                    Done! I’ll message you when the price drops below ₹60,000.
                  </div>
                )}
              </div>
            </div>
            <div className="composer" aria-hidden="true">
              <Plus />
              <span />
              <Camera size={21} />
              <Mic size={21} />
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function App() {
  const [modal, setModal] = useState(""),
    [copied, setCopied] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const rows = stores
    .map((store, i) => {
      const listed = [69900, 67999, 68990, 69490][i];
      const cap = [5000, 1500, 3000, 2000][i];
      const discount =
        listed >= 50000 ? Math.min(Math.floor(listed * 0.1), cap) : 0;
      return {
        store,
        listed,
        discount,
        effective: listed - discount,
        seller: [
          "Marketplace seller",
          "Marketplace seller",
          "Croma",
          "Reliance Digital",
        ][i],
        days: [3, 4, 1, 2][i],
        product,
        bank: bank,
        stock: "In stock",
        time: "14 Dec 2026, 9:41 IST",
      };
    })
    .sort((a, b) => a.effective - b.effective);
  const best = rows[0];
  function open(name: string) {
    setCopied(false);
    setModal(name);
    dialog.current?.showModal();
  }
  function start() {
    if (/^\d{8,15}$/.test(number))
      window.open(
        "https://wa.me/" + number + "?text=" + encodeURIComponent(message),
        "_blank",
        "noopener",
      );
    else open("Start on WhatsApp");
  }
  function cta(label = "Start on WhatsApp") {
    return (
      <button className="pill whatsapp-cta" onClick={start}>
        <WhatsAppLogo /> {label}
      </button>
    );
  }
  function report() {
    open("Sample results");
  }
  function download(type: string) {
    const data =
      type === "json"
        ? JSON.stringify(rows, null, 2)
        : [
            Object.keys(best).join(","),
            ...rows.map((r) =>
              Object.values(r)
                .map((v) => JSON.stringify(v))
                .join(","),
            ),
          ].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([data], { type: "text/plain;charset=utf-8" }),
    );
    a.download = "dealmate-sample." + type;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const brand = (
    <a className="brand" href="#top">
      <AssetSlot slotId="BRAND_LOGO" />
      DealMate
    </a>
  );
  const nav = links.map(([id, label]) => (
    <a key={id} href={"#" + id}>
      {label}
    </a>
  ));
  return (
    <>
      <main id="top">
        <section className="hero">
          {brand}
          <h1>
            The best gadget deals
            <br />
            in one WhatsApp chat
          </h1>
          <p>
            DealMate compares live prices and bank offers across four Indian
            stores in one message.
          </p>
          <button className="pill primary whatsapp-cta" onClick={start}>
            <WhatsAppLogo /> Start on WhatsApp
          </button>
          <Showcase />
        </section>
        <PhoneDemo rows={rows} report={report} />
        <section className="wrap space" id="stores">
          <h2>All four stores, every time.</h2>
          <p>
            Even a blocked page or a missing listing gets a line in your
            results.
          </p>
          <div className="four">
            {stores.map((s, i) => (
              <div key={s}>
                <h3>{s}</h3>
                <small>Sample · 9:41 IST</small>
                <span className={"status s" + i}>
                  {
                    [
                      "✓ In stock",
                      "Out of stock",
                      "Blocked / CAPTCHA",
                      "Listing not found",
                    ][i]
                  }
                </span>
              </div>
            ))}
          </div>
        </section>
        <section className="light" id="math">
          <div className="wrap space">
            <h2>What will you actually pay?</h2>
            <div className="grid6">
              {(
                [
                  [
                    Calculator,
                    "One discount. Clear maths.",
                    "Start with the listed price, not MRP. Apply the best eligible instant discount once, after checking the minimum spend and cap.",
                    "FEATURE_OFFER_MATH_VISUAL",
                  ],
                  [
                    FileText,
                    "See the evidence.",
                    "Follow each store’s progress, compare sellers and delivery, and export CSV or JSON.",
                    "FEATURE_EVIDENCE_DASHBOARD_VISUAL",
                  ],
                  [
                    ScanSearch,
                    "Only the right gadget.",
                    "We score each match to filter out cases, chargers, screen guards and renewed listings.",
                    "FEATURE_FILTER_VISUAL",
                  ],
                  [
                    Bell,
                    "Let the price come to you.",
                    "Reply with a target. DealMate checks on a schedule and sends a WhatsApp alert when the price dips below it.",
                    "FEATURE_PRICE_ALERT_VISUAL",
                  ],
                ] as const
              ).map(([Icon, title, copy, id], i) => (
                <article key={title}>
                  <Icon />
                  <h3>{title}</h3>
                  <p>{copy}</p>
                  {i === 2 ? (
                    <div className="matches">
                      <AssetSlot slotId="LAPTOP" />
                      <div>
                        ✓ MacBook Air M3
                        <br />
                        <s>Laptop sleeve</s>
                        <br />
                        <s>Renewed MacBook</s>
                      </div>
                    </div>
                  ) : i === 1 ? (
                    <div className="evidence">
                      {rows.map((r) => (
                        <div key={r.store}>
                          {r.store}
                          <b>{money(r.effective)}</b>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <AssetSlot slotId={id} />
                  )}
                  {i === 0 ? (
                    <p>
                      Example · 10% off orders from ₹50,000, capped at ₹5,000.
                      Cashback and no-cost EMI stay separate.
                    </p>
                  ) : i === 1 ? (
                    <button onClick={report}>Open sample results ↗</button>
                  ) : null}
                </article>
              ))}
            </div>
          </div>
        </section>
        <section className="dark" id="how">
          <div className="wrap space">
            <h2>How DealMate works</h2>
            <div className="steps">
              {[
                [
                  "Send a text.",
                  "Share the model, pincode, bank and card type on WhatsApp. No extra app or signup.",
                ],
                [
                  "Compare four stores.",
                  "We check live listings and apply the eligible instant offer with its minimum spend and cap.",
                ],
                [
                  "Buy or track.",
                  "Tap “Buy here” to check out on the retailer’s site yourself, or set a price alert.",
                ],
              ].map(([h, p], i) => (
                <div key={h}>
                  <em>0{i + 1}</em>
                  <h3>{h}</h3>
                  <p>{p}</p>
                </div>
              ))}
            </div>
          </div>
        </section>
        <section className="wrap space" id="privacy">
          <h2>Built with hard rules.</h2>
          <div className="four">
            {(
              [
                [
                  ShieldCheck,
                  "You check out",
                  "We never log in, add to your cart or buy for you.",
                ],
                [
                  CreditCard,
                  "No card numbers",
                  "Only bank and card type are saved for offers. We reject 12–19 digit card numbers. Never send OTPs or passwords.",
                ],
                [
                  Trash2,
                  "Send /forget",
                  "Immediately delete your data, including chats, saved cards and tracked items.",
                ],
                [
                  Clock3,
                  "Check the source",
                  "Every price comes with a retailer link and the time we checked it in IST.",
                ],
              ] as const
            ).map(([Icon, h, p]) => (
              <div key={h}>
                <Icon />
                <h3>{h}</h3>
                <p>{p}</p>
              </div>
            ))}
          </div>
        </section>
        <section className="wrap policies" aria-label="Legal information">
          <article id="terms">
            <h3>Terms and Conditions</h3>
            <p>Our terms will be published here.</p>
          </article>
          <article id="privacy-policy">
            <h3>Privacy Policy</h3>
            <p>Our privacy policy will be published here.</p>
          </article>
        </section>
        <section className="closing">
          <div className="wrap">
            <div>
              <h2>Got a gadget in mind?</h2>
              {cta()}
            </div>
            {assets.WHATSAPP_QR_CODE.ready && (
              <AssetSlot slotId="WHATSAPP_QR_CODE" />
            )}
          </div>
        </section>
      </main>
      <footer className="wrap">
        <div>
          {brand}
          <div>
            <strong>Product</strong>
            {nav.slice(0, 3)}
          </div>
          <div>
            <strong>Trust & transparency</strong>
            {nav[3]}
            <a href="#terms">Terms and Conditions</a>
            <a href="#privacy-policy">Privacy Policy</a>
            <button onClick={report}>Sample results ↗</button>
          </div>
        </div>
        Built for TinyFish × GDG Build Day with AI coding assistance. Prices are
        informational and time-stamped—always confirm on the retailer's page
        before buying.
      </footer>
      <dialog ref={dialog}>
        <button
          className="close"
          aria-label="Close"
          onClick={() => dialog.current?.close()}
        >
          <X />
        </button>
        <h3>{modal}</h3>
        {modal === "Start on WhatsApp" ? (
          <>
            <p>
              The DealMate number isn’t linked yet. Copy a message to try when
              it’s available.
            </p>
            <p>{message}</p>
            <button
              className="pill"
              onClick={async () => {
                await navigator.clipboard.writeText(message);
                setCopied(true);
              }}
            >
              {copied ? "Copied!" : "Copy message"}
            </button>
          </>
        ) : (
          <>
            <p>
              {product} · {bank} · 9:41 IST
            </p>
            {rows.map((r) => (
              <details key={r.store}>
                <summary>
                  {r.store} · {money(r.effective)}
                </summary>
                {r.seller} · In stock · {r.days}d delivery
                <br />
                Listed {money(r.listed)} ·{" "}
                {r.discount
                  ? "10% instant discount on ₹50,000+, capped at " +
                    money(r.discount)
                  : "No instant offer"}
                <br />
                Buy here ↗ (preview only)
              </details>
            ))}
            <p>Illustrative data · 4 of 4 checked · /r/demo</p>
            <div className="flex gap-3">
              {["csv", "json"].map((t) => (
                <button key={t} className="pill" onClick={() => download(t)}>
                  <Download size={16} />
                  {t.toUpperCase()}
                </button>
              ))}
            </div>
          </>
        )}
      </dialog>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
