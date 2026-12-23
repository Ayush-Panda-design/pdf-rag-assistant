import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { Dispatch, SetStateAction } from "react";

/** These are never thrown away to save memory, only when somebody signs in or out. */
export const KEPT = "kept";

/**
 * State that is still there when the person comes back from another page of the app. What arrives
 * after they have left, such as the answer to a save, still changes it.
 */
export function useKept<T>(name: string, first: T): [T, Dispatch<SetStateAction<T>>] {
  const queryClient = useQueryClient();
  const key = [KEPT, name];
  const latest = () => queryClient.getQueryData<T>(key) ?? first;
  const [value, setValue] = useState(latest);
  return [
    value,
    (change) => {
      const next = change instanceof Function ? change(latest()) : change;
      queryClient.setQueryData(key, next);
      setValue(() => next);
    },
  ];
}
