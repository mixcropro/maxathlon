import { render, screen } from "@testing-library/react";
import HomePage from "./page";

describe("HomePage smoke test", () => {
  it("renders a main landmark with the product heading", () => {
    render(<HomePage />);
    const main = screen.getByRole("main");
    expect(main).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "EnduranceOS" })).toBeInTheDocument();
  });

  it("states that no coaching features exist yet (no false capability claims)", () => {
    render(<HomePage />);
    expect(
      screen.getByText(/no accounts, athlete data, or coaching features/i),
    ).toBeInTheDocument();
  });
});
