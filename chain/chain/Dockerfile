FROM node:22-slim
WORKDIR /app/chain
COPY chain/package*.json chain/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY chain/ ./
COPY ml/models/ ../ml/models/
RUN npx hardhat build
CMD ["npx", "hardhat", "node", "--hostname", "0.0.0.0"]
