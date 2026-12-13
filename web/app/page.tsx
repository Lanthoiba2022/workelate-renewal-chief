import { redirect } from "next/navigation";

import { DEFAULT_SIZE } from "@/lib/sizes";

export default function Home() {
  redirect(`/${DEFAULT_SIZE}`);
}
