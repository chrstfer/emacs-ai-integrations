#!/usr/bin/awk -f
# use with jq, eg. `jq -r '.[] | ("-" * .headline_level) + " (" + .line + ")"'`

function json_escape(str) {
    gsub(/\\/, "\\\\", str)   # 1. Escape backslashes first
    gsub(/"/, "\\\"", str)    # 2. Escape double quotes
    gsub(/\t/, "\\t", str)    # 3. Escape tabs (optional, good for safety)
    return str
}

BEGIN {
  print "["
}

/^\*.*/ {
  count++

  headline_contents = ""
  headline_start = 2
  todo_heading = "false"

  if ($2 ~ /todo|TODO/) {
    todo_heading = "true"
    headline_start+=1
  }    
  
  for (i=headline_start; i<=NF; i++) {
    headline_contents=headline_contents (i==headline_start ? "" : OFS) $i
  }

  headline_level=gsub(/\*/, "&", $1)  
    
  printf "%s{", sep
  printf "\"match_id\": %s, ", count
  printf "\"line\": \"%s\", ", NR
  printf "\"headline_level\": %s, ", headline_level
  printf "\"headline_content\": \"%s\", ", json_escape(headline_contents)
  printf "\"todo\": \"%s\"", todo_heading
  printf "}"
  sep=","
}

END { print "]" }
