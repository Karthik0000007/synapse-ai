import { redirect } from "next/navigation";

export default async function Home({ params }: PageProps<"/[locale]">) {
  redirect(`/${(await params).locale}/dashboard`);
}
