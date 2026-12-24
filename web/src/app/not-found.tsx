import { EmptyState, TextLink } from "@/components/ui/states";

export default function NotFound() {
  return (
    <EmptyState title="There is no workspace at this address." action={<TextLink href="/incidents">Go to Incident Intelligence</TextLink>}>
      Check the link, or choose a workspace from the navigation.
    </EmptyState>
  );
}
