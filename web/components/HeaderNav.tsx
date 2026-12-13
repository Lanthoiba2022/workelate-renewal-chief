"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { DEFAULT_SIZE, SIZE_LABELS, SIZES, parseSize } from "@/lib/sizes";
import type { DatasetSize } from "@/lib/types";

/** The size named by the first path segment, if any. */
function sizeFromPath(pathname: string): DatasetSize | null {
  return parseSize(pathname.split("/")[1]);
}

/** Where the size switch leads: the same kind of page at the other size. */
function switchTarget(pathname: string, size: DatasetSize): string {
  const parts = pathname.split("/");
  if (parseSize(parts[1]) && parts[2] === "replay") return `/${size}/replay`;
  return `/${size}`;
}

export function HeaderNav() {
  const pathname = usePathname() ?? "/";
  const current = sizeFromPath(pathname);
  const size = current ?? DEFAULT_SIZE;
  const section = pathname.startsWith("/performance")
    ? "performance"
    : current && pathname.split("/")[2] === "replay"
      ? "replay"
      : current
        ? "overview"
        : null;

  const links = [
    { key: "overview", href: `/${size}`, label: "Overview" },
    { key: "replay", href: `/${size}/replay`, label: "Replay" },
    { key: "performance", href: "/performance", label: "Performance" },
  ] as const;

  return (
    <div className="flex flex-1 flex-wrap items-center justify-between gap-3">
      <nav aria-label="Main">
        <ul className="flex items-center gap-1">
          {links.map((link) => {
            const active = section === link.key;
            return (
              <li key={link.key}>
                <Link
                  href={link.href}
                  aria-current={active ? "page" : undefined}
                  className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                    active
                      ? "bg-white/15 text-white"
                      : "text-sky-100 hover:bg-white/10 hover:text-white"
                  }`}
                >
                  {link.label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="flex items-center gap-2" role="group" aria-label="Dataset size">
        <span className="text-xs text-sky-100">Dataset</span>
        <div className="flex rounded-lg bg-black/20 p-0.5">
          {SIZES.map((option) => {
            const active = current === option;
            return (
              <Link
                key={option}
                href={switchTarget(pathname, option)}
                aria-current={active ? "true" : undefined}
                className={`rounded-md px-2.5 py-1 text-xs font-semibold whitespace-nowrap ${
                  active ? "bg-white text-brand-strong shadow-sm" : "text-sky-50 hover:bg-white/10"
                }`}
              >
                {SIZE_LABELS[option].long}
              </Link>
            );
          })}
        </div>
      </div>
    </div>
  );
}
