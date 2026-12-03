import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { FieldEditor } from "./FieldEditor";
import type { DateFieldValue, FieldValue } from "../types";

afterEach(cleanup);

function Harness({ initial, multiline }: { initial: FieldValue; multiline?: boolean }) {
  const [v, setV] = useState(initial);
  return (
    <>
      <FieldEditor field="full_name" value={v} onChange={setV} multiline={multiline} />
      <output data-testid="state">{v.state}</output>
      <output data-testid="value">{v.value}</output>
    </>
  );
}

describe("FieldEditor", () => {
  it("renders an RTL Arabic input", () => {
    render(<Harness initial={{ value: "", state: "unset" }} />);
    const input = screen.getByRole("textbox");
    expect(input.getAttribute("dir")).toBe("rtl");
    expect(input.getAttribute("lang")).toBe("ar");
  });

  it("typing marks the field readable", () => {
    render(<Harness initial={{ value: "", state: "unset" }} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "محمد" } });
    expect(screen.getByTestId("state").textContent).toBe("legible");
    expect(screen.getByTestId("value").textContent).toBe("محمد");
  });

  it("marking unreadable clears and disables the input, and text is restored when switching back", () => {
    render(<Harness initial={{ value: "محمد", state: "legible" }} />);
    fireEvent.click(screen.getByRole("radio", { name: /Unreadable/ }));
    expect(screen.getByTestId("value").textContent).toBe("");
    expect(screen.getByTestId("state").textContent).toBe("unreadable");
    expect((screen.getByRole("textbox") as HTMLInputElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("radio", { name: /Partial/ }));
    expect(screen.getByTestId("value").textContent).toBe("محمد");
    expect(screen.getByTestId("state").textContent).toBe("partially_legible");
  });

  it("inserting the illegible marker sets partially legible", () => {
    render(<Harness initial={{ value: "محمد", state: "legible" }} multiline />);
    fireEvent.click(screen.getByRole("button", { name: /Mark illegible part/ }));
    expect(screen.getByTestId("value").textContent).toContain("[؟]");
    expect(screen.getByTestId("state").textContent).toBe("partially_legible");
  });

  it("date fields expose a calendar selector", () => {
    const Dates = () => {
      const [v, setV] = useState<DateFieldValue>({ value: "", state: "unset", calendar: "unknown" });
      return (
        <>
          <FieldEditor field="death_date" value={v} onChange={setV} />
          <output data-testid="cal">{v.calendar}</output>
        </>
      );
    };
    render(<Dates />);
    fireEvent.change(screen.getByLabelText(/Death date calendar/), { target: { value: "hijri" } });
    expect(screen.getByTestId("cal").textContent).toBe("hijri");
  });

  it("Hebrew inscriptions are RTL with lang=he and Hebrew labels", () => {
    render(<FieldEditor field="full_name" language="hebrew" value={{ value: "", state: "unset" }} onChange={() => {}} />);
    const input = screen.getByRole("textbox");
    expect(input.getAttribute("dir")).toBe("rtl");
    expect(input.getAttribute("lang")).toBe("he");
    expect(input.getAttribute("placeholder")).toBe("שם מלא…");
  });

  it("mixed-language inscriptions stay RTL without a single lang tag", () => {
    render(<FieldEditor field="inscription" multiline language="mixed" value={{ value: "", state: "unset" }} onChange={() => {}} />);
    const input = screen.getByRole("textbox");
    expect(input.getAttribute("dir")).toBe("rtl");
    expect(input.getAttribute("lang")).toBeNull();
  });
});
