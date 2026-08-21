/**
 * The four things every list screen tracks, in one place.
 *
 * All four are server parameters, never client-side slicing — `DataTable` sorts
 * nothing and `PaginationBar` slices nothing. Changing the search term or the
 * sort resets to page 1, because staying on page 7 of a result set that just
 * became three rows long shows an empty table and reads as a bug.
 */

import { useState } from "react";

export type ListState = {
  page: number;
  size: number;
  sort: string;
  search: string;
  setPage: (page: number) => void;
  setSize: (size: number) => void;
  setSort: (sort: string) => void;
  setSearch: (search: string) => void;
};

export function useListState(defaultSort: string, defaultSize = 20): ListState {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(defaultSize);
  const [sort, setSortRaw] = useState(defaultSort);
  const [search, setSearchRaw] = useState("");

  return {
    page,
    size,
    sort,
    search,
    setPage,
    setSize,
    setSort: (value: string) => {
      setSortRaw(value);
      setPage(1);
    },
    setSearch: (value: string) => {
      setSearchRaw(value);
      setPage(1);
    },
  };
}
