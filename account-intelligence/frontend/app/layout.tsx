import type { Metadata } from "next";
import "./globals.css";
import cfg from "@/agent.config";

export const metadata: Metadata = {
  title: `${cfg.name} · AlphaHelion Agent Lab`,
  description: cfg.tagline,
  robots: { index: false, follow: false }
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-dvh bg-ink-50 text-ink-800">{children}</body>
    </html>
  );
}
