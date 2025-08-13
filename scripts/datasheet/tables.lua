-- Give every table explicit column widths so wide datasheet tables wrap
-- inside the text block instead of running off the page.
--
-- Pipe tables written as `|---|---|` carry no width information, and pandoc
-- then emits natural width LaTeX columns that overflow. This filter assigns a
-- relative width per column, weighted by the longest cell in that column.

local MAX_CHARS = 60

-- A column must be wide enough for its longest unbreakable token, otherwise
-- code spans and file paths spill into the next column.
-- Monospace runs wider than the proportional body face, so a code token needs
-- more column than its character count suggests.
local CODE_RATIO = 1.4

local function longest_token(text, ratio)
  local longest = 0
  for word in text:gmatch("%S+") do
    local length = (utf8.len(word) or #word) * ratio
    if length > longest then
      longest = length
    end
  end
  return longest
end

local function cell_width(cell)
  local text = pandoc.utils.stringify(cell.contents)
  local longest = longest_token(text, 1)

  pandoc.walk_block(pandoc.Div(cell.contents), {
    Code = function(code)
      local length = longest_token(code.text, CODE_RATIO)
      if length > longest then
        longest = length
      end
      return nil
    end,
  })

  local total = utf8.len(text) or #text
  if total > MAX_CHARS then
    total = MAX_CHARS
  end
  if longest > total then
    return longest
  end
  return total
end

local function scan(rows, widths)
  for _, row in ipairs(rows) do
    for index, cell in ipairs(row.cells) do
      local width = cell_width(cell)
      if widths[index] and width > widths[index] then
        widths[index] = width
      end
    end
  end
end

function Table(table_element)
  local count = #table_element.colspecs
  if count == 0 then
    return table_element
  end

  for _, spec in ipairs(table_element.colspecs) do
    if type(spec[2]) == "number" then
      return table_element
    end
  end

  local widths = {}
  for index = 1, count do
    widths[index] = 1
  end

  scan(table_element.head.rows, widths)
  for _, body in ipairs(table_element.bodies) do
    scan(body.body, widths)
  end

  local total = 0
  for index = 1, count do
    total = total + widths[index]
  end

  for index = 1, count do
    table_element.colspecs[index][2] = widths[index] / total
  end

  return table_element
end
