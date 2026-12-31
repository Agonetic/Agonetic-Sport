import { Analytics } from "@vercel/analytics/next";
import { SpeedInsights } from "@vercel/speed-insights/next";

export default function MeasurementTools({ beforeSend }) {
  return (
    <>
      <SpeedInsights beforeSend={beforeSend} />
      <Analytics beforeSend={beforeSend} />
    </>
  );
}
