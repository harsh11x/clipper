import { Suspense } from "react";
import JobView from "@/components/JobView";

export default function JobPage() {
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-4xl flex-1 px-6 py-16">
          <div className="cf-shimmer h-32 rounded-3xl" />
        </div>
      }
    >
      <JobView />
    </Suspense>
  );
}
