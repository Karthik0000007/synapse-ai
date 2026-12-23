"use client";

import { useIntl } from "react-intl";

export function Heading() {
  const intl = useIntl();
  return (
    <header>
      <h1>{intl.formatMessage({ id: "app.title" })}</h1>
      <p>{intl.formatMessage({ id: "app.tagline" })}</p>
    </header>
  );
}
