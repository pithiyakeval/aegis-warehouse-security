import type { Metadata } from "next";
import localFont from "next/font/local";

import { Navigation } from "@/components/shell/navigation";
import { StatusStrip } from "@/components/shell/status-strip";

import "./globals.css";

// Self-hosted (SIL OFL, licences in src/fonts): no request to a font service.
const inter = localFont({
  src: [
    { path: "../fonts/inter-latin-400-normal.woff2", weight: "400", style: "normal" },
    { path: "../fonts/inter-latin-500-normal.woff2", weight: "500", style: "normal" },
    { path: "../fonts/inter-latin-600-normal.woff2", weight: "600", style: "normal" },
  ],
  variable: "--font-inter",
  display: "swap",
});
const jetbrains = localFont({
  src: [
    { path: "../fonts/jetbrains-mono-latin-400-normal.woff2", weight: "400", style: "normal" },
    { path: "../fonts/jetbrains-mono-latin-500-normal.woff2", weight: "500", style: "normal" },
  ],
  variable: "--font-jetbrains",
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: "AEGIS", template: "%s · AEGIS" },
  description: "AEGIS intelligence workstation: drone missions, incidents, evidence and the AI analyst.",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrains.variable}`}>
      <body>
        <a
          href="#workspace"
          className="sr-only z-50 rounded bg-accent px-3 py-2 text-on-accent focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
        >
          Skip to workspace
        </a>
        <div className="flex min-h-dvh flex-col lg:flex-row">
          <Navigation />
          <div className="flex min-w-0 flex-1 flex-col">
            <StatusStrip />
            <main id="workspace" className="mx-auto w-full max-w-[90rem] flex-1 px-4 pt-8 pb-24 sm:px-6 sm:pt-10 lg:px-12 lg:pt-14">
              {children}
            </main>
          </div>
        </div>
      </body>
    </html>
  );
}
