type Slot = {
  slotId: string;
  filePath: string;
  recommendedDimensions: string;
  aspectRatio: string;
  theme: "light" | "dark";
  description: string;
  ready: boolean;
  copy: string;
};
function photo(
  slotId: string,
  description: string,
  width = 700,
  height = 700,
): Slot {
  return {
    slotId,
    filePath: "/assets/" + slotId.toLowerCase() + ".webp",
    recommendedDimensions: width + "x" + height + "px",
    aspectRatio: width + " / " + height,
    theme: "light",
    ready: true,
    description,
    copy: description,
  };
}
export const assets = {
  PHONE: photo("PHONE", "Ultramarine iPhone 16", 1500, 938),
  AUDIO: photo("AUDIO", "Orange wireless headphones"),
  WATCH: photo("WATCH", "Smartwatch with mint band", 1200, 750),
  BUDS: photo("BUDS", "White wireless earbuds", 1200, 750),
  CAMERA: photo("CAMERA", "Silver mirrorless camera", 1200, 750),
  LAPTOP: photo("LAPTOP", "Silver MacBook Air"),
  BRAND_LOGO: {
    slotId: "BRAND_LOGO",
    filePath: "/assets/logo.svg",
    recommendedDimensions: "120x120px",
    aspectRatio: "120 / 120",
    theme: "dark",
    description: "",
    ready: true,
    copy: "DM",
  },
  HERO_STAGE_ILLUSTRATION: {
    slotId: "HERO_STAGE_ILLUSTRATION",
    filePath: "/assets/chat.png",
    recommendedDimensions: "1000x200px",
    aspectRatio: "1000 / 200",
    theme: "light",
    description: "WhatsApp chat header",
    ready: false,
    copy: "One text. Four price checks.",
  },
  FEATURE_OFFER_MATH_VISUAL: {
    slotId: "FEATURE_OFFER_MATH_VISUAL",
    filePath: "/assets/math.png",
    recommendedDimensions: "1200x280px",
    aspectRatio: "1200 / 280",
    theme: "light",
    description: "Listed price minus one instant offer",
    ready: false,
    copy: "₹69,900 − ₹5,000 = ₹64,900",
  },
  FEATURE_EVIDENCE_DASHBOARD_VISUAL: {
    slotId: "FEATURE_EVIDENCE_DASHBOARD_VISUAL",
    filePath: "/assets/results.png",
    recommendedDimensions: "800x200px",
    aspectRatio: "800 / 200",
    theme: "light",
    description: "Retailer evidence report",
    ready: false,
    copy: "/r/demo",
  },
  FEATURE_FILTER_VISUAL: {
    slotId: "FEATURE_FILTER_VISUAL",
    filePath: "/assets/filter.png",
    recommendedDimensions: "800x200px",
    aspectRatio: "800 / 200",
    theme: "light",
    description: "Product matching illustration",
    ready: false,
    copy: "Phone ≠ phone case.",
  },
  FEATURE_PRICE_ALERT_VISUAL: {
    slotId: "FEATURE_PRICE_ALERT_VISUAL",
    filePath: "/assets/alert.png",
    recommendedDimensions: "1200x280px",
    aspectRatio: "1200 / 280",
    theme: "light",
    description: "Price tracking chat bubble",
    ready: false,
    copy: "“Track this, alert me under ₹65,000”",
  },
  WHATSAPP_QR_CODE: {
    slotId: "WHATSAPP_QR_CODE",
    filePath: "/assets/qr.svg",
    recommendedDimensions: "480x480px",
    aspectRatio: "480 / 480",
    theme: "light",
    description: "Scan to message DealMate on WhatsApp",
    ready: true,
    copy: "Say hi ↗",
  },
} satisfies Record<string, Slot>;
