import { redirect } from "next/navigation";

// The Command Centre is the landing workspace.
export default function Home() {
  redirect("/command");
}
